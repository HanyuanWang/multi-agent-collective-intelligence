"""Official arXiv RSS/API discovery using mature, licensed feed parsers.

RSS cleanup helpers below are adapted from ustiniansy/paper_push,
sources/arxiv_source.py at f7abf801b08a89502fe049365a1537406a14c229,
Apache-2.0. Modified here: feedparser receives safe-transport bytes, versions are
preserved, raw feed snapshots are resumable, and no ranking discards metadata.
See third_party/paper_push/LICENSE and NOTICE for upstream attribution.

feedparser is used as a library (BSD-2-Clause), not reimplemented. Networking is
delegated to the application's bounded public-only transport, never to a feed URL
parser that might fetch unchecked URLs. A feed summary is metadata, not fulltext.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import feedparser

from . import acquisition

DEFAULT_CATEGORIES = ('cs.AI', 'cs.CL', 'cs.CV', 'cs.LG', 'cs.NE', 'cs.IR', 'stat.ML')
COMPONENT_VERSION = 'paper-push-adapted-feedparser-1.0'
DATE_SCOPE_POLICY = 'utc-calendar-half-open-v2'
UPSTREAM = {'repository': 'https://github.com/ustiniansy/paper_push',
            'commit': 'f7abf801b08a89502fe049365a1537406a14c229',
            'path': 'sources/arxiv_source.py', 'license': 'Apache-2.0',
            'adapted_helpers': ['_HTMLStripper', '_strip_html', '_clean_title', '_clean_abstract']}
_ID = re.compile(r'(?:\d{4}\.\d{4,5}|[a-z][a-z.\-]+/\d{7})(?:v\d+)?', re.I)
_CATEGORY = re.compile(r'[a-z][a-z\-]*(?:\.[A-Za-z][A-Za-z\-]*)?')


# Adapted from the pinned Apache-2.0 paper_push source; see module notice.
class _HTMLStripper(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fed = []

    def handle_data(self, data):
        self.fed.append(data)

    def get_data(self):
        return ''.join(self.fed)


def _strip_html(html):
    stripper = _HTMLStripper()
    stripper.feed(str(html or ''))
    stripper.close()
    return stripper.get_data().strip()


def _clean_title(title):
    return re.sub(r'\s*\(arXiv:[^)]+\)\s*$', '', str(title or '')).strip()


def _clean_abstract(raw):
    text = _strip_html(raw)
    text = re.sub(r'^arXiv:\S+\s+Announce\s+Type:\s+\S+\s*\n?', '', text, flags=re.I)
    text = re.sub(r'^Abstract\s*:\s*', '', text, flags=re.I)
    text = re.sub(r'\s*Subjects?\s*:.*$', '', text, flags=re.S | re.I)
    return text.strip()


def _jsonable(value):
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _date_iso(value):
    if not value:
        return None
    try:
        return datetime(*value[:6], tzinfo=timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError):
        return None


def _identifier(entry):
    # Prefer version-bearing GUIDs; a versionless /abs link must not erase vN.
    values = [entry.get('id', ''), entry.get('arxiv_id', ''), entry.get('link', '')]
    raw_summary = _strip_html(entry.get('summary', entry.get('description', '')))
    summary_id = re.match(r'^arXiv:([^\s]+)', raw_summary, re.I)
    if summary_id:
        values.insert(1, summary_id[1])
    found = []
    for value in values:
        value = str(value).strip()
        if value.startswith(('http://', 'https://')):
            parts = urlsplit(value)
            if (parts.hostname or '').lower() not in ('arxiv.org', 'www.arxiv.org', 'export.arxiv.org'):
                continue
            value = re.sub(r'^/(?:abs|pdf|html)/', '', parts.path).removesuffix('.pdf')
        value = re.sub(r'^(?:oai:)?arxiv\.org:', '', value, flags=re.I)
        value = re.sub(r'^arxiv:', '', value, flags=re.I)
        if _ID.fullmatch(value):
            found.append(value)
    return next((v for v in found if re.search(r'v\d+$', v)), found[0] if found else None)


def _authors(entry, is_rss):
    result = []
    raw_authors = entry.get('authors') or []
    if not raw_authors and entry.get('author'):
        raw_authors = [{'name': entry['author']}]
    for person in raw_authors:
        name = _strip_html(person.get('name', ''))
        # The official RSS specification defines dc:creator as a comma-separated
        # list; Atom names are already discrete and are never split by commas.
        names = [n.strip() for n in name.split(',') if n.strip()] if is_rss else [name]
        for name in names:
            if name:
                result.append({'name': name, 'affiliation': person.get('arxiv_affiliation') or person.get('affiliation'),
                               'identity_status': 'unverified', 'raw': _jsonable(person)})
    return result


def parse_feed(raw, *, source_url, is_rss, matching_scope=None):
    """Return every parseable entry and explicit gaps, without model selection."""
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise acquisition.AcquisitionError('XML实体声明不受支持', code='unsafe_xml')
    parsed = feedparser.parse(raw, sanitize_html=False, resolve_relative_uris=False)
    if not parsed.get('version'):
        raise acquisition.AcquisitionError('响应不是可识别的RSS/Atom元数据Feed', code='feed_invalid')
    if not is_rss and not parsed['version'].startswith('atom'):
        raise acquisition.AcquisitionError('arXiv API未返回Atom元数据Feed', code='feed_type_mismatch')
    if parsed.get('bozo'):
        problem = parsed.get('bozo_exception')
        # Encoding mismatch warnings can be harmless; malformed/truncated XML
        # must never be reported as a complete, empty successful feed.
        if type(problem).__name__ not in ('CharacterEncodingOverride', 'NonXMLContentType'):
            raise acquisition.AcquisitionError('RSS/Atom结构不完整: ' + type(problem).__name__, code='feed_parse_failed')
    entries = parsed.get('entries', [])
    candidates, unparsed = [], []
    for index, entry in enumerate(entries):
        identifier = _identifier(entry)
        if not identifier:
            if '/api/errors' in str(entry.get('id', '')) or str(entry.get('title', '')).strip().lower() == 'error':
                raise acquisition.AcquisitionError('arXiv拒绝查询: ' + _strip_html(entry.get('summary', ''))[:300], code='upstream_query_error')
            unparsed.append({'entry_index': index, 'reason': 'arxiv_identity_unresolved', 'raw_entry': _jsonable(entry)})
            continue
        version = re.search(r'v\d+$', identifier)
        canonical = re.sub(r'v\d+$', '', identifier)
        summary = entry.get('summary', entry.get('description', ''))
        announcement = entry.get('arxiv_announce_type')
        if not announcement:
            announce_match = re.search(r'Announce\s+Type\s*:\s*([\w-]+)', _strip_html(summary), re.I)
            announcement = announce_match[1] if announce_match else None
        authors = _authors(entry, is_rss)
        published = entry.get('published') or None
        updated = entry.get('updated') if 'updated' in entry else None
        doi = entry.get('arxiv_doi') or None
        journal = entry.get('arxiv_journal_ref') or entry.get('arxiv_journal_reference') or None
        candidates.append({'url': 'https://arxiv.org/abs/' + identifier, 'kind': 'paper',
            'title': _clean_title(_strip_html(entry.get('title', identifier))),
            'metadata': {
                'arxiv_id': identifier, 'canonical_arxiv_id': canonical,
                'arxiv_version': version[0] if version else None,
                'version': version[0] if version else None,
                'version_status': 'explicit_upstream' if version else 'not_provided_by_feed',
                'authors': authors, 'authors_raw': _jsonable(entry.get('authors', [])),
                'affiliations': list(dict.fromkeys([a['affiliation'] for a in authors if isinstance(a.get('affiliation'), str)] +
                    ([entry['arxiv_affiliation']] if isinstance(entry.get('arxiv_affiliation'), str) else []))),
                'affiliation_mapping_status': 'explicit_entry_metadata_not_verified_author_binding',
                'institution_identity_status': 'not_inferred_from_name_or_query',
                'abstract': _clean_abstract(summary), 'content_status': 'metadata_only',
                'categories': [tag.get('term', '') for tag in entry.get('tags', []) if tag.get('term')],
                'doi': doi, 'journal_reference': journal,
                'publication_status': 'journal_reference_reported_unverified' if journal else 'preprint_unverified',
                'announcement_type': announcement,
                # RSS publication time is the announcement/update announcement,
                # not necessarily the paper's original submission/version time.
                'announced_at': (_date_iso(entry.get('published_parsed')) or published) if is_rss else None,
                'first_submitted_at': published if not is_rss else None,
                'version_at': updated if not is_rss else None,
                'license': entry.get('rights') or entry.get('license') or None,
                'links': _jsonable(entry.get('links', [])),
                'discovery': 'arxiv_official_rss' if is_rss else 'arxiv_official_api',
                'source_url': source_url, 'matching_scope': _jsonable(matching_scope or {}),
                'raw_entry': _jsonable(entry), 'parser': 'feedparser/' + feedparser.__version__,
                'discovery_component': COMPONENT_VERSION,
            }})
    feed = _jsonable(parsed.get('feed', {}))
    return {'candidates': candidates, 'feed': feed, 'raw_entry_count': len(entries),
            'unparsed_entries': unparsed, 'feed_version': parsed['version']}


def _categories(scope, defaults=True):
    categories = scope.get('categories')
    if categories is None and scope.get('category'):
        categories = [scope['category']]
    if categories is None:
        categories = list(DEFAULT_CATEGORIES) if defaults else []
    if isinstance(categories, str):
        categories = categories.split('+')
    if not isinstance(categories, (list, tuple)) or len(categories) > 50:
        raise acquisition.AcquisitionError('分类列表不合法', code='invalid_scope')
    result = list(dict.fromkeys(categories))
    if any(not isinstance(c, str) or not _CATEGORY.fullmatch(c) for c in result):
        raise acquisition.AcquisitionError('分类名称不合法', code='invalid_scope')
    return result


def _rss(scope, cursor, limit):
    categories = _categories(scope)
    if not categories:
        raise acquisition.AcquisitionError('RSS需要至少一个分类', code='invalid_scope')
    endpoint = 'https://rss.arxiv.org/rss/' + '+'.join(categories)
    scope_key = hashlib.sha256(endpoint.encode()).hexdigest()
    if cursor.get('scope_key') and cursor['scope_key'] != scope_key:
        raise acquisition.AcquisitionError('RSS游标与分类范围不匹配', code='invalid_cursor')
    offset = int(cursor.get('offset', 0))
    if offset < 0:
        raise acquisition.AcquisitionError('RSS游标偏移不合法', code='invalid_cursor')
    if cursor.get('snapshot_sha256'):
        digest = cursor['snapshot_sha256']
        if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
            raise acquisition.AcquisitionError('RSS快照标识不合法', code='invalid_cursor')
        raw_path = acquisition.raw_asset(digest)
        if not raw_path.is_file():
            raise acquisition.AcquisitionError('RSS续跑快照缺失；不静默跳到新Feed', code='snapshot_missing')
        raw = raw_path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise acquisition.AcquisitionError('RSS快照完整性错误', code='snapshot_corrupt')
        fetched_at = cursor.get('snapshot_fetched_at')
    else:
        response = acquisition.fetch(endpoint, 20_000_000)
        raw, digest, fetched_at = response['body'], response['raw_sha256'], response['fetched_at']
        # Production transport already stores content-addressed assets. This
        # assertion prevents silently returning a cursor that cannot be resumed.
        raw_path = acquisition.raw_asset(digest)
        if not raw_path.is_file():
            raw_path.parent.mkdir(parents=True, exist_ok=True)
            with raw_path.open('xb') as handle:
                handle.write(raw)
    page = parse_feed(raw, source_url=endpoint, is_rss=True, matching_scope=scope)
    entries = page['candidates']
    batch = entries[offset:offset + limit]
    next_offset = offset + len(batch)
    coverage = {'provider': 'arxiv_rss', 'endpoint': endpoint, 'categories': categories,
                'snapshot_sha256': digest, 'snapshot_fetched_at': fetched_at,
                'total_in_snapshot': len(entries), 'raw_entry_count': page['raw_entry_count'],
                'page_start': offset, 'page_count': len(batch), 'unparsed_entries': page['unparsed_entries'],
                'empty_feed': page['raw_entry_count'] == 0, 'partial_parse': bool(page['unparsed_entries']),
                'unresolved_entry_count': len(page['unparsed_entries']),
                'feed_published_at': page['feed'].get('published'), 'feed_updated_at': page['feed'].get('updated') if 'updated' in page['feed'] else None,
                'metadata_only': True, 'model_filter_applied': False, 'history_coverage_complete': False,
                'combined_feed_result_limit': 2000, 'feed_may_be_truncated': page['raw_entry_count'] >= 2000,
                'needs_api_backfill': True,
                'boundary': 'Current feed snapshot only; RSS has no historical pagination. API/date partitions are required for missed days/history.',
                'parser': 'feedparser/' + feedparser.__version__, 'upstream_component': UPSTREAM}
    return {'candidates': batch, 'cursor': {'scope_key': scope_key, 'offset': next_offset,
            'snapshot_sha256': digest, 'snapshot_fetched_at': fetched_at},
            'exhausted': next_offset >= len(entries), 'coverage': coverage}


def _terms(values, field):
    if values is None:
        return None
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple)) or len(values) > 50:
        raise acquisition.AcquisitionError('主题/作者列表不合法', code='invalid_scope')
    if any(not isinstance(v, str) or not v.strip() or len(v) > 500 for v in values):
        raise acquisition.AcquisitionError('主题/作者值不合法', code='invalid_scope')
    return '(' + ' OR '.join(field + ':"' + v.replace('"', '') + '"' for v in values) + ')' if values else None


def calendar_date_bounds(scope):
    """UTC inclusive calendar days, expressed as a half-open instant interval.

    The official API's YYYYMMDDHHMM endpoint denotes minute :00. Using 2359
    loses the last 59 seconds. ANDNOT removes the exact next-day midnight from
    the inclusive transport range without filtering or rewriting source rows.
    """
    if not (scope.get('start_date') or scope.get('end_date')):
        return None
    if scope.get('date_field', 'submittedDate') != 'submittedDate':
        raise acquisition.AcquisitionError('当前官方文档仅保证submittedDate范围筛选；更新检测使用lastUpdatedDate排序与重叠巡检', code='unsupported_date_filter')
    try:
        start_value = scope.get('start_date', '1991-01-01')
        end_value = scope.get('end_date', datetime.now(timezone.utc).date().isoformat())
        if any(not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value)
               for value in (start_value, end_value)):
            raise ValueError('strict ISO calendar day required')
        start_day = date.fromisoformat(start_value)
        end_day = date.fromisoformat(end_value)
        # Compare the requested days before expanding the inclusive end.
        if start_day > end_day:
            raise acquisition.AcquisitionError('开始日期晚于结束日期', code='invalid_scope')
        exclusive_day = end_day + timedelta(days=1)
    except (TypeError, ValueError, OverflowError) as exc:
        raise acquisition.AcquisitionError('日期须为YYYY-MM-DD且结束日须能计算次日', code='invalid_scope') from exc
    return {'requested_start_date': start_day.isoformat(), 'requested_end_date': end_day.isoformat(),
            'start_inclusive_utc': start_day.isoformat() + 'T00:00:00Z',
            'end_exclusive_utc': exclusive_day.isoformat() + 'T00:00:00Z',
            'query_start_minute': start_day.isoformat().replace('-', '') + '0000',
            'query_end_exclusive_minute': exclusive_day.isoformat().replace('-', '') + '0000'}


def _build_query(scope):
    """Only documented arXiv fields; institutions need verified publications."""
    if scope.get('institution'):
        raise acquisition.AcquisitionError('arXiv没有可依赖的完整机构检索字段；请使用已核实的机构Publications来源，而非把机构名当作者或全文关键词', code='institution_source_required')
    parts = []
    query = scope.get('query') or scope.get('topic')
    if query:
        if not isinstance(query, str) or len(query) > 4000:
            raise acquisition.AcquisitionError('查询不合法', code='invalid_scope')
        if not re.search(r'\b(?:all|ti|au|abs|cat|id|submittedDate):', query):
            query = 'all:"' + query.replace('"', '') + '"'
        parts.append('(' + query + ')')
    categories = _categories(scope, defaults=not bool(query or scope.get('authors') or scope.get('author')))
    if categories:
        parts.append('(' + ' OR '.join('cat:' + c for c in categories) + ')')
    for values, field in ((scope.get('keywords'), 'all'), (scope.get('authors') or scope.get('author'), 'au')):
        term = _terms(values, field)
        if term:
            parts.append(term)
    if scope.get('institution') and not parts:
        raise acquisition.AcquisitionError('arXiv没有可依赖的完整机构检索字段；请提供已核实的机构论文入口', code='institution_source_required')
    bounds = calendar_date_bounds(scope)
    if bounds:
        start = bounds['query_start_minute'];end = bounds['query_end_exclusive_minute']
        parts.append('(submittedDate:[' + start + ' TO ' + end + '] ANDNOT submittedDate:[' + end + ' TO ' + end + '])')
    if not parts:
        raise acquisition.AcquisitionError('检索范围不能为空', code='invalid_scope')
    return ' AND '.join(parts), bounds


def build_query(scope):
    """Only documented arXiv fields; institutions need verified publications."""
    return _build_query(scope)[0]


def _api(scope, cursor, limit):
    ids = scope.get('ids')
    if ids is not None and (not isinstance(ids, (list, tuple)) or not 1 <= len(ids) <= 100 or
                            any(not isinstance(v, str) or not _ID.fullmatch(v) for v in ids)):
        raise acquisition.AcquisitionError('id_list须为1至100个有效arXiv ID', code='invalid_scope')
    query_fields = ('query', 'topic', 'keywords', 'authors', 'author', 'categories', 'category', 'start_date', 'end_date', 'institution')
    query, date_bounds = _build_query(scope) if not ids or any(scope.get(k) for k in query_fields) else (None, None)
    watermark = None
    if scope.get('updated_since'):
        try:
            watermark = datetime.fromisoformat(scope['updated_since'].replace('Z', '+00:00'))
            if watermark.tzinfo is None:
                raise ValueError('timezone required')
            watermark = watermark.astimezone(timezone.utc)
        except (TypeError, ValueError, AttributeError) as exc:
            raise acquisition.AcquisitionError('updated_since须为带时区ISO时间', code='invalid_scope') from exc
    sort_by=scope.get('sort_by','lastUpdatedDate');sort_order=scope.get('sort_order','descending')
    if sort_by not in ('lastUpdatedDate','submittedDate','relevance') or sort_order not in ('ascending','descending'):
        raise acquisition.AcquisitionError('Unsupported official API sort',code='invalid_scope')
    cursor_scope={'query':query,'ids':ids,'updated_since':scope.get('updated_since')}
    if date_bounds:
        cursor_scope.update(calendar_date_policy=DATE_SCOPE_POLICY,calendar_date_bounds=date_bounds)
    if sort_by!='lastUpdatedDate' or sort_order!='descending':
        cursor_scope.update(sort_by=sort_by,sort_order=sort_order)
    scope_key = hashlib.sha256(json.dumps(cursor_scope, sort_keys=True).encode()).hexdigest()
    if cursor.get('scope_key') and cursor['scope_key'] != scope_key:
        raise acquisition.AcquisitionError('API游标与检索范围不匹配', code='invalid_cursor')
    start = int(cursor.get('start', 0))
    if start < 0:
        raise acquisition.AcquisitionError('API游标不合法', code='invalid_cursor')
    if start >= 30000:
        raise acquisition.AcquisitionError('超过API检索窗口；需按日期/主题分区，保留原游标', code='partition_required')
    page_size = min(limit, 2000, 30000 - start)
    params = {'start': start, 'max_results': page_size, 'sortBy': sort_by, 'sortOrder': sort_order}
    if query:
        params['search_query'] = query
    if ids:
        params['id_list'] = ','.join(ids)
    endpoint = 'https://export.arxiv.org/api/query?' + urlencode(params)
    response = acquisition.fetch(endpoint, 20_000_000)
    page = parse_feed(response['body'], source_url=endpoint, is_rss=False, matching_scope=scope)
    total_raw = page['feed'].get('opensearch_totalresults')
    try:
        total = int(total_raw) if total_raw is not None else None
    except (TypeError, ValueError):
        total = None
    next_start = start + page['raw_entry_count']
    # Advance by raw entries, even when an entry has an unresolved identity.
    exhausted = next_start >= total if total is not None else page['raw_entry_count'] < page_size
    needs_partition = next_start >= 30000 and not exhausted
    empty_inconsistent = not page['raw_entry_count'] and total is not None and start < total
    if empty_inconsistent:
        raise acquisition.AcquisitionError('API声明仍有结果但返回空页；不判定覆盖完成', code='empty_page_inconsistent')
    update_times = []
    for candidate in page['candidates']:
        value = candidate['metadata'].get('version_at')
        try:
            observed = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if observed.tzinfo is not None:
                update_times.append(observed.astimezone(timezone.utc))
        except (AttributeError, TypeError, ValueError):
            pass
    # A frozen, local stopping watermark is deliberately not an unsupported
    # lastUpdatedDate search field. Save the entire crossing page as metadata.
    watermark_reached = bool(watermark and update_times and
                             len(update_times) == page['raw_entry_count'] and min(update_times) < watermark)
    if watermark_reached:
        exhausted = True
        needs_partition = False
    coverage = {'provider': 'arxiv_api', 'endpoint': endpoint, 'query': query,
                'page_start': start, 'page_count': len(page['candidates']), 'raw_entry_count': page['raw_entry_count'],
                'total_reported': total, 'unparsed_entries': page['unparsed_entries'],
                'partial_parse': bool(page['unparsed_entries']), 'unresolved_entry_count': len(page['unparsed_entries']),
                'needs_partition': needs_partition, 'search_window_limit': 30000, 'ids': ids,
                'updated_since': watermark.isoformat() if watermark else None,
                'watermark_reached': watermark_reached, 'query_history_exhausted': next_start >= total if total is not None else None,
                'crossing_page_kept_in_full': True,
                'raw_sha256': response['raw_sha256'], 'raw_path': response['raw_path'],
                'checked_at': response['fetched_at'], 'metadata_only': True, 'model_filter_applied': False,
                'sort_by': sort_by, 'sort_order': sort_order, 'date_filter': 'submittedDate' if date_bounds else None,
                'calendar_date_policy': DATE_SCOPE_POLICY if date_bounds else None, 'calendar_date_bounds': date_bounds,
                'institution_filter_applied': False, 'author_identity_verified': False,
                'boundary': ('Recent-updates window stopped at a local frozen watermark, entire crossing page retained; not full history. ' if watermark else '') +
                    'Official API query matches; offset pages can shift during updates. Use overlapping cycles and per-version deduplication; partitions required beyond the API window.',
                'parser': 'feedparser/' + feedparser.__version__, 'upstream_component': UPSTREAM}
    return {'candidates': page['candidates'], 'cursor': {'start': next_start, 'scope_key': scope_key},
            'exhausted': exhausted, 'coverage': coverage}


def discover(scope, cursor=None, limit=50):
    """One resumable metadata page; every matching entry is returned before ranking."""
    if not isinstance(scope, dict) or not isinstance(cursor or {}, dict):
        raise acquisition.AcquisitionError('任务范围或游标不合法', code='invalid_scope')
    try:
        limit = int(limit)
    except (TypeError, ValueError) as exc:
        raise acquisition.AcquisitionError('分页大小不合法', code='invalid_scope') from exc
    if not 1 <= limit <= 2000:
        raise acquisition.AcquisitionError('分页大小须为1至2000', code='invalid_scope')
    provider = scope.get('provider', 'arxiv_api')
    if provider in ('arxiv_rss', 'rss'):
        return _rss(scope, cursor or {}, limit)
    if provider in ('arxiv_api', 'arxiv'):
        return _api(scope, cursor or {}, limit)
    raise acquisition.AcquisitionError('该模块仅处理arXiv官方RSS/API', code='unsupported_provider')


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Read-only official arXiv connector validation')
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--category', default='cs.AI')
    parser.add_argument('--id', dest='arxiv_id')
    args = parser.parse_args()
    if not args.live:
        parser.error('Use --live to fetch official metadata; this does not download papers or execute code')
    checked_at = datetime.now(timezone.utc)
    report = {'checked_at': checked_at.isoformat(), 'feedparser_version': feedparser.__version__,
              'reuse': UPSTREAM, 'records': [], 'scope_note': 'First-page connector validation; not complete monitoring coverage'}
    api_scope = {'provider': 'arxiv_api', 'ids': [args.arxiv_id]} if args.arxiv_id else {'provider': 'arxiv_api', 'categories': ['cs.CL'], 'query': 'ti:attention'}
    for scope in ({'provider': 'arxiv_rss', 'categories': [args.category]}, api_scope):
        try:
            result = discover(scope, limit=5)
            report['records'].append({'scope': scope, 'status': 'success', **result})
            print(scope['provider'], 'success', len(result['candidates']), flush=True)
        except Exception as exc:
            report['records'].append({'scope': scope, 'status': 'failed', 'code': getattr(exc, 'code', type(exc).__name__), 'error': str(exc)})
            print(scope['provider'], 'failed', getattr(exc, 'code', type(exc).__name__), flush=True)
    destination = acquisition.data_dir() / 'acceptance' / ('arxiv-monitor-' + checked_at.strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    destination.parent.mkdir(exist_ok=True)
    with destination.open('x', encoding='utf-8') as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    print(str(destination), flush=True)
