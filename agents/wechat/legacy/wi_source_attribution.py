"""Derived, evidence-bound publisher attribution. No writes or network requests.

CONFIRMED means that the article URL/account identifier matches a recorded
historical account mapping. It does not certify current institutional ownership,
article accessibility, or full-text integrity. Search targets never prove origin.
"""
from __future__ import annotations

import base64
import re
from collections import defaultdict
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit

VERSION = 'source-attribution-1.1'
LABELS = {'CONFIRMED': '历史稳定标识映射', 'SOURCE_DISCLOSED': '文章来源披露，稳定身份待核',
          'PENDING': '来源公众号待核实', 'NON_WECHAT': '实际来源非公众号原文'}
PRIVATE_QUERY = re.compile(r'token|credential|password|secret|cookie|authorization|session|ticket|signature|xsec', re.I)


def safe_url(value):
    """Keep public source links, never credentials or request/session parameters."""
    try:
        parsed = urlsplit(str(value or ''))
        if parsed.scheme not in ('http', 'https') or not parsed.hostname:
            return ''
        netloc = parsed.hostname + (':' + str(parsed.port) if parsed.port else '')
        pairs = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if not PRIVATE_QUERY.search(k)]
        if parsed.hostname == 'mp.weixin.qq.com':
            pairs = [(k, v) for k, v in pairs if k in ('__biz', 'mid', 'idx', 'sn')]
        return urlunsplit((parsed.scheme, netloc, parsed.path, urlencode(pairs), ''))
    except (ValueError, TypeError):
        return ''


def _host(value):
    try:
        return (urlsplit(value or '').hostname or '').removeprefix('www.')
    except (ValueError, TypeError):
        return ''


def _book_from_url(value):
    if _host(value) != 'mp.weixin.qq.com':
        return ''
    try:
        encoded = parse_qs(urlsplit(value).query).get('__biz', [''])[0]
        number = base64.b64decode(encoded + '=' * (-len(encoded) % 4), validate=True).decode('ascii')
        return 'MP_WXS_' + number if re.fullmatch(r'\d{3,24}', number) else ''
    except (ValueError, UnicodeError):
        return ''


def _members_by_stable(members):
    result = defaultdict(list)
    for member in members:
        if member.get('stable_id'):
            result[member['stable_id']].append(member)
    return result


def _one_member(stable, index):
    candidates = index.get(stable, [])
    if not candidates or len({x.get('account_name') for x in candidates}) != 1:
        return None
    # A historical basis is required; a configured identifier by itself is not proof.
    candidates = [x for x in candidates if (x.get('identity_evidence') or {}).get('recorded_basis')]
    return candidates[0] if candidates else None


def _reported_name(doc, metadata):
    """Only explicit public-account statements, never generic source-name matching."""
    for index, paragraph in enumerate(doc.get('paragraphs') or []):
        text = paragraph.get('text', '') if isinstance(paragraph, dict) else str(paragraph)
        # Bounded attribution lines; a mention in the article body is not attribution.
        if len(text) > 350:
            continue
        match = re.search(r'(?:本文|文章|内容)?(?:转载自|来源于?|首发于|来自)[：: \s]*'
                          r'(?:微信)?公众号[：: \s“"「《]*([^\n，,。；;：:"”」》()（）]{2,40})', text)
        if match:
            name = re.split(r'\s+(?:更新于|发布于|作者|编辑)\s*[：:]?', match.group(1).strip(), maxsplit=1)[0].strip()
            return name, {'kind': 'explicit_reprint_statement', 'location': paragraph.get('id', '') if isinstance(paragraph, dict) else '',
                          'quote': text[:350]}
        # Explicit standalone bylines are common in authorized media copies.
        # Keep them as the page's reported origin, never a stable-ID confirmation.
        if index < 24:
            byline = re.fullmatch(r'\s*([^|｜（）()\n，,。；;：:]{2,40}?)\s*(?:[（(]\s*公众号[：:]\s*([A-Za-z][A-Za-z0-9_-]{2,63})\s*[）)]|[|｜]\s*公众号\s+([A-Za-z][A-Za-z0-9_-]{2,63}))\s*', text)
            if byline:
                return byline.group(1).strip(), {
                    'kind': 'explicit_publication_credit_line',
                    'location': paragraph.get('id', '') if isinstance(paragraph, dict) else '',
                    'quote': text,
                    'reported_wechat_id': byline.group(2) or byline.group(3),
                    'stable_identity_confirmed': False,
                }
    # Manual archives may carry an explicitly typed original account declaration.
    declared = metadata.get('original_wechat_account_name')
    if declared and metadata.get('original_account_evidence'):
        return str(declared)[:100], {'kind': 'explicit_original_account_metadata', 'location': 'metadata.original_wechat_account_name',
                                    'quote': str(metadata['original_account_evidence'])[:350]}
    return '', None


def resolve_attribution(row, article=None, lead=None, members=(), sources=(), member_index=None):
    """Pure resolver; all confirmations include a directly matching identifier."""
    row = dict(row)
    article = article or {}
    lead = lead or {}
    doc = article.get('document') or row.get('source_document') or row.get('document') or {}
    metadata = doc.get('metadata') or {}
    url = safe_url(article.get('url') or row.get('url') or row.get('source_url') or doc.get('url') or lead.get('url'))
    source_kind = article.get('source_kind') or row.get('source_kind') or doc.get('source_kind') or lead.get('source_kind') or 'unknown'
    host = _host(url)
    is_wechat = host == 'mp.weixin.qq.com' or (host == 'weread.qq.com' and source_kind == 'wechat')
    metadata_only = bool(row.get('metadata_only') or metadata.get('search_snippet_is_not_body')
                         or metadata.get('record_type') == 'ARTICLE_LEAD'
                         or metadata.get('provider') in ('web__run', 'bing_public_rss')
                         or doc.get('integrity_status') == 'TITLE_ONLY')
    direct_name = str(doc.get('publisher') or article.get('publisher') or '').strip() if not metadata_only else ''
    publisher = (direct_name if is_wechat else '') or host or '来源待核实'
    if host == 'mp.weixin.qq.com':
        original_url = url
    else:
        original_url = next((safe_url(v) for v in (metadata.get('original_wechat_url'), lead.get('original_wechat_url'),
                            doc.get('original_url')) if _host(v) == 'mp.weixin.qq.com'), '')
    index = member_index if member_index is not None else _members_by_stable(members)
    evidence = []
    stable = _book_from_url(url) if is_wechat else ''
    matching_url_identifier = bool(stable)
    authenticated_stable = str(metadata.get('weread_book_id') or '')
    authenticated_review = str(metadata.get('weread_review_id') or '')
    if (is_wechat and not stable and metadata.get('authenticated_read')
            and re.fullmatch(r'MP_WXS_\d{3,24}', authenticated_stable)
            and authenticated_review.startswith(authenticated_stable + '_')):
        stable = authenticated_stable
        evidence.append({'kind': 'authenticated_article_account_identifier', 'location': 'metadata.weread_book_id',
                         'value': stable})
    member = _one_member(stable, index)
    name = ''
    account_id = None
    reported_name, reported_evidence = ('', None) if metadata_only else _reported_name(doc, metadata)
    status = 'PENDING' if is_wechat or source_kind == 'wechat' or not host else 'NON_WECHAT'
    if member and is_wechat:
        name = member['account_name']
        account_id = member['id']
        status = 'CONFIRMED'
        if matching_url_identifier:
            evidence.append({'kind': 'article_link_account_identifier', 'location': 'source_url.__biz',
                             'value': stable, 'url': url})
        evidence.append({'kind': 'recorded_historical_account_mapping', 'location': 'scope_members.identity_evidence.recorded_basis',
                         'record_id': account_id, 'value': (member.get('identity_evidence') or {}).get('recorded_basis'),
                         'identity_status': member.get('identity_status')})
        if direct_name and direct_name != name:
            # Conflicting page names must not be silently resolved by registry precedence.
            status = 'PENDING'
            evidence.append({'kind': 'publisher_name_conflict', 'page_name': direct_name, 'recorded_name': name})
            reported_name = direct_name
            name = ''
            account_id = None
    elif is_wechat and direct_name and (metadata.get('authenticated_read') or metadata.get('wechat_biz')):
        name = direct_name
        status = 'SOURCE_DISCLOSED'
        evidence.append({'kind': 'original_article_publisher', 'location': 'document.publisher', 'value': name, 'url': url})
    elif is_wechat and not evidence:
        evidence.append({'kind': 'missing_article_account_proof', 'reason': '搜索目标、account_hint及检索关联account_id不构成来源证明'})
    if not is_wechat and original_url:
        original_member = _one_member(_book_from_url(original_url), index)
        if original_member:
            reported_name = original_member['account_name']
        evidence.append({'kind': 'reported_original_link', 'url': original_url,
                         'reason': '实际访问来源仍为本站；原链接存在不证明公众号正文获取或转载对应关系'})
    if reported_evidence:
        evidence.append(reported_evidence)
    if not is_wechat:
        # A search target and an official-site source subject are never WeChat attribution.
        name = ''
        account_id = None
    source_type = ('AUTHORIZED_FEED' if source_kind == 'authorized_feed' else
                   'LOCAL_ARCHIVE' if source_kind == 'manual' else
                   'WECHAT_ORIGINAL' if is_wechat else
                   'PAPER' if host in ('arxiv.org', 'openreview.net') or host.endswith('.aclanthology.org') else
                   'REPORT' if urlsplit(url).path.lower().endswith('.pdf') else
                   'OFFICIAL_WEBSITE' if source_kind == 'official' else
                   'MEDIA' if host else 'UNKNOWN')
    if not is_wechat:
        matching_sources = {x.get('name') for x in sources if x.get('kind') == 'official' and _host(x.get('url')) == host}
        if len(matching_sources) == 1:
            publisher = matching_sources.pop()
    if is_wechat and name:
        publisher = name
    return {'wechat_account_name': name, 'account_id': account_id, 'account_stable_id': stable if account_id else None,
            'attribution_status': status, 'attribution_label': LABELS[status], 'attribution_evidence': evidence,
            'original_wechat_url': original_url, 'reported_wechat_account_name': reported_name,
            'actual_publisher': publisher, 'reported_publisher': direct_name if not is_wechat else '',
            'actual_publisher_basis': 'source_account_mapping_or_disclosure' if is_wechat and name else 'registered_domain_or_actual_host',
            'source_kind': source_kind, 'source_url': url,
            'acquisition_source_type': source_type,
            'official_subject_relation_status': member.get('identity_status') if member and account_id else 'NOT_ESTABLISHED',
            'current_official_identity_verified': False, 'fulltext_verification_implied': False,
            'method': VERSION}


def _article_id(row):
    return row.get('source_article_id') or row.get('article_id') or (row.get('id') if row.get('document') else None)


def _version(row):
    return row.get('source_version') or row.get('article_version') or row.get('version')


def _load_context(rows, conn):
    """At most six bulk queries per page, never one query per article or fact."""
    members = conn.execute('SELECT id,account_name,stable_id,identity_status,identity_evidence FROM scope_members').fetchall()
    sources = conn.execute('SELECT name,kind,url FROM sources').fetchall()
    document_ids = list({r['document_id'] for r in rows if r.get('document_id') and not _article_id(r)})
    documents = {}
    if document_ids:
        documents = {r['id']: r for r in conn.execute('SELECT id,source_article_id,source_version,source_lead_id,url,source_kind,metadata_only FROM research_documents WHERE id=ANY(%s)', (document_ids,)).fetchall()}
    expanded = [{**documents.get(r.get('document_id'), {}), **r} for r in rows]
    ids = list({_article_id(r) for r in expanded if _article_id(r)})
    articles = {}
    versions = {}
    if ids:
        # Original immutable version is preferred below; retain current only when no version is requested.
        for article in conn.execute("SELECT id,url,publisher,source_kind,version,jsonb_build_object('metadata',document->'metadata','publisher',document->'publisher','source_kind',document->'source_kind','url',document->'url','integrity_status',document->'integrity_status','paragraphs',(jsonb_path_query_array(document, '$.paragraphs[0 to 23]') || jsonb_path_query_array(document, '$.paragraphs[*] ? (@.text like_regex \"(转载|来源|首发|来自).{0,20}公众号\")'))) AS document FROM articles WHERE id=ANY(%s)", (ids,)).fetchall():
            articles[article['id']] = article
        requested_versions = list({int(_version(r)) for r in expanded if _version(r)})
        if requested_versions:
            for version in conn.execute("SELECT article_id,version,jsonb_build_object('metadata',document->'metadata','publisher',document->'publisher','source_kind',document->'source_kind','url',document->'url','integrity_status',document->'integrity_status','paragraphs',(jsonb_path_query_array(document, '$.paragraphs[0 to 23]') || jsonb_path_query_array(document, '$.paragraphs[*] ? (@.text like_regex \"(转载|来源|首发|来自).{0,20}公众号\")'))) AS document FROM article_versions WHERE article_id=ANY(%s) AND version=ANY(%s)", (ids, requested_versions)).fetchall():
                versions[(version['article_id'], version['version'])] = version['document']
    lead_ids = list({r['source_lead_id'] for r in expanded if r.get('source_lead_id')})
    leads = {r['id']: r for r in conn.execute('SELECT id,url,source_kind,original_wechat_url FROM article_leads WHERE id=ANY(%s)', (lead_ids,)).fetchall()} if lead_ids else {}
    return expanded, members, sources, articles, versions, leads


def attach_sources(rows, conn=None):
    """Return copies enriched with nested source_attribution, without mutation/write."""
    rows = [dict(r) for r in rows]
    if not rows:
        return rows
    if conn is None:
        import wi_db as db
        with db.connection() as connection:
            return attach_sources(rows, conn=connection)
    expanded, members, sources, articles, versions, leads = _load_context(rows, conn)
    index = _members_by_stable(members)
    result = []
    resolved = {}
    for original, row in zip(rows, expanded):
        article = dict(articles.get(_article_id(row), {}))
        if _version(row) and article:
            immutable = versions.get((_article_id(row), int(_version(row))))
            if immutable:
                article['document'] = immutable
                article['url'] = immutable.get('url') or row.get('url') or row.get('source_url') or ''
                article['publisher'] = immutable.get('publisher') or ''
                article['source_kind'] = immutable.get('source_kind') or row.get('source_kind') or 'unknown'
            else:
                # Never use later article identity/publisher/URL for missing immutable evidence.
                article = {'id': _article_id(row), 'document': {'metadata': {}, 'source_evidence_missing': True}, 'publisher': '',
                           'url': row.get('url') or row.get('source_url') or '',
                           'source_kind': row.get('source_kind') or 'unknown'}
        cache_key = (_article_id(row), _version(row), row.get('url'), row.get('source_url'),
                     row.get('source_kind'), row.get('metadata_only'), row.get('source_lead_id'))
        if cache_key not in resolved:
            resolved[cache_key] = resolve_attribution(row, article,
                leads.get(row.get('source_lead_id')), members, sources, index)
        result.append({**original, 'source_attribution': dict(resolved[cache_key])})
    return result


attach_attributions = attach_sources
