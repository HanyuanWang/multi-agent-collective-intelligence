"""GitHub monitoring built on PyGithub 2.10.0, not a parallel scraping client.

The unmodified LGPL-3.0-or-later library supplies repository objects, endpoint
methods and pagination. SafeRequester adapts only its transport to this service's
public-IP-validated, cached, globally rate-limited acquisition.fetch. No third-party
repository scripts run. Every endpoint/page is a durable caller checkpoint.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import datetime, timezone
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from github.Organization import Organization
from github.GithubObject import GithubObject
from github.PaginatedList import PaginatedList
from github.Repository import Repository

from . import acquisition

COMPONENT = 'PyGithub==2.10.0'
_NAME = re.compile(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+')
_ACCOUNT = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}')


def _now():
    return datetime.now(timezone.utc).isoformat()


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class SafeRequester:
    """Minimal documented requester protocol used by pinned PyGithub objects.

    It deliberately has no write, GraphQL, upload, token or alternative HTTP path.
    """
    per_page = 100
    is_lazy = True
    is_not_lazy = False

    def __init__(self, per_page=100):
        self.per_page = max(1, min(100, int(per_page)))
        self.last_response = None
        self.last_data = None
        self.responses = []

    def check_me(self, obj):
        return None

    def requestJsonAndCheck(self, verb, url, parameters=None, headers=None, input=None, **kwargs):
        if verb != 'GET' or input is not None:
            raise acquisition.AcquisitionError('GitHub monitor is read-only', code='read_only')
        if url.startswith('/'):
            url = 'https://api.github.com' + url
        parts = urlsplit(url)
        if parts.scheme != 'https' or parts.hostname != 'api.github.com' or parts.username or parts.password or parts.port not in (None, 443):
            raise acquisition.AcquisitionError('GitHub API endpoint rejected', code='unsafe_github_endpoint')
        if not re.match(r'^/(?:repos/|orgs/|search/repositories)', parts.path):
            raise acquisition.AcquisitionError('GitHub API endpoint not supported', code='unsupported_github_endpoint')
        pairs = list(parse_qsl(parts.query))
        if parameters:
            pairs += [(key, value) for key, value in parameters.items() if value is not None]
        endpoint = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs, doseq=True), ''))
        response = acquisition.fetch(endpoint, max_bytes=12_000_000)
        try:
            data = json.loads(response['body'])
        except (ValueError, UnicodeDecodeError) as exc:
            raise acquisition.AcquisitionError('GitHub response is not JSON', code='github_parse_failed') from exc
        self.last_response, self.last_data = response, data
        self.responses.append({key: response.get(key) for key in ('url', 'raw_sha256', 'raw_path', 'fetched_at', 'not_modified')})
        return response.get('headers', {}), data


def _repository_name(scope):
    value = scope.get('repository') or scope.get('repo')
    if not value:
        parts = urlsplit(scope.get('url', ''))
        if parts.hostname not in ('github.com', 'www.github.com') or parts.username or parts.password:
            raise acquisition.AcquisitionError('A public GitHub repository URL is required', code='invalid_repository')
        value = '/'.join(parts.path.strip('/').split('/')[:2])
    value = str(value).removesuffix('.git')
    if not _NAME.fullmatch(value) or value.split('/')[0].lower() in ('orgs', 'topics', 'search', 'settings', 'marketplace'):
        raise acquisition.AcquisitionError('Invalid GitHub owner/repository', code='invalid_repository')
    return value


def _next(response):
    header = response.get('headers', {}).get('link', '')
    match = re.search(r'<([^>]+)>;\s*rel="next"', header)
    if match:
        parts = urlsplit(match[1])
        if parts.hostname != 'api.github.com' or parts.scheme != 'https':
            raise acquisition.AcquisitionError('Invalid GitHub next-page link', code='invalid_cursor')
        return match[1]
    return None


def _repo(requester, raw):
    return Repository(requester, {}, raw, completed=True)


def _returned_data(row):
    # CompletableGithubObject.raw_data would fetch each object's detail endpoint.
    # Use the base accessor for precisely the already-returned page payload, keeping
    # request budgets explicit rather than triggering hidden lazy completions.
    return row if isinstance(row, dict) else GithubObject.raw_data.fget(row)


def _candidate(row, discovery, **metadata):
    raw = _returned_data(row)
    return {'url': raw['html_url'], 'kind': 'repository', 'title': raw['full_name'],
            'metadata': {'repository_id': raw['id'], 'description': raw.get('description'),
                         'created_at': raw.get('created_at'), 'pushed_at': raw.get('pushed_at'),
                         'archived': raw.get('archived'), 'fork': raw.get('fork'),
                         'license': raw.get('license'), 'homepage': raw.get('homepage'),
                         'discovery': discovery, 'official_status': 'pending_review', **metadata}}


def discover_search(scope, cursor=None, limit=50):
    """One PyGithub search page; all returned matches remain candidates."""
    cursor = cursor or {}
    query = str(scope.get('query', '')).strip()
    if not query:
        raise acquisition.AcquisitionError('GitHub query is required', code='invalid_scope')
    if scope.get('start_date') or scope.get('end_date'):
        field = 'pushed' if scope.get('date_field') == 'pushed' else 'created'
        query += f" {field}:{scope.get('start_date', '2008-01-01')}..{scope.get('end_date', datetime.now(timezone.utc).date().isoformat())}"
    requester = SafeRequester(limit)
    page = int(cursor.get('page', 0))
    if page < 0 or int(cursor.get('seen', 0)) >= 1000:
        raise acquisition.AcquisitionError('GitHub search requires narrower partitions', code='search_partition_required')
    collection = PaginatedList(Repository, requester, 'https://api.github.com/search/repositories',
                               {'q': query, 'sort': 'updated', 'order': 'desc'})
    results = collection.get_page(page)
    payload = requester.last_data
    total = int(payload.get('total_count', 0))
    incomplete = bool(payload.get('incomplete_results'))
    seen = int(cursor.get('seen', 0)) + len(results)
    next_url = _next(requester.last_response)
    partition = seen >= 1000 or (not next_url and (incomplete or total > 1000))
    return {'candidates': [_candidate(row, 'github_keyword_search', query=query) for row in results],
            'cursor': {'page': page + 1, 'seen': seen, 'next_url': next_url if not partition else None},
            'exhausted': not next_url and not incomplete and total <= 1000,
            'coverage': {'provider': 'github_search', 'component': COMPONENT, 'query': query,
                         'total_reported': total, 'page_count': len(results), 'seen': seen,
                         'incomplete_results': incomplete, 'needs_partition': partition,
                         'search_window': 1000, 'model_filter_applied': False,
                         'raw_responses': requester.responses}}


def discover_organization(scope, cursor=None, limit=100):
    cursor = cursor or {}
    organization = scope.get('organization')
    if not organization:
        organization = urlsplit(scope.get('url', '')).path.strip('/').split('/')[0]
    if not isinstance(organization, str) or not _ACCOUNT.fullmatch(organization):
        raise acquisition.AcquisitionError('Invalid GitHub organization', code='invalid_organization')
    requester = SafeRequester(limit)
    org = Organization(requester, {}, {'login': organization, 'url': 'https://api.github.com/orgs/' + organization}, completed=True)
    page = int(cursor.get('page', 0))
    if page < 0:
        raise acquisition.AcquisitionError('Invalid page', code='invalid_cursor')
    results = org.get_repos(type='public', sort='pushed', direction='desc').get_page(page)
    next_url = _next(requester.last_response)
    return {'candidates': [_candidate(row, 'organization_repository_listing', organization=organization,
                                      organization_identity_evidence=scope.get('organization_evidence')) for row in results],
            'cursor': {'page': page + 1, 'next_url': next_url}, 'exhausted': not next_url,
            'coverage': {'provider': 'github_organization', 'component': COMPONENT, 'organization': organization,
                         'page_count': len(results), 'public_repositories_only': True, 'identity_status': 'pending_review',
                         'raw_responses': requester.responses}}


def _result(state, requester, exhausted=False):
    state['snapshot'].setdefault('raw_responses', []).extend(requester.responses)
    snapshot = state['snapshot']
    coverage = snapshot['coverage']
    return {'candidates': [], 'cursor': state, 'exhausted': exhausted,
            'coverage': {**coverage, 'phase': state['phase'], 'component': COMPONENT,
                         'snapshot_complete': exhausted}, 'snapshot': snapshot, 'observations': []}


def check_repository(scope, cursor=None, limit=100):
    """Advance exactly one endpoint/page. Persist cursor before the next call.

    Release/tag pagination is exhausted rather than taking the top few entries.
    Commit history is intentionally the latest default-branch page, disclosed as
    such; it is not a complete commit archive. Recursive tree truncation is explicit.
    """
    requester = SafeRequester(min(limit, 100))
    state = json.loads(json.dumps(cursor or {}))
    name = _repository_name(scope)
    if state.get('repository') and state['repository'].casefold() != name.casefold():
        raise acquisition.AcquisitionError('Cursor belongs to another repository', code='invalid_cursor')
    if not state:
        headers, raw = requester.requestJsonAndCheck('GET', '/repos/' + name)
        repository = _repo(requester, raw)
        raw = _returned_data(repository)
        state = {'repository': name, 'phase': 'commits', 'repo_raw': raw,
                 'snapshot': {'repository_id': raw['id'], 'full_name': raw['full_name'],
                              'source_url': raw['html_url'], 'default_branch': raw.get('default_branch'),
                              'created_at': raw.get('created_at'), 'pushed_at': raw.get('pushed_at'),
                              'updated_at': raw.get('updated_at'), 'archived': raw.get('archived'),
                              'disabled': raw.get('disabled'), 'fork': raw.get('fork'),
                              'homepage': raw.get('homepage'), 'license': raw.get('license'),
                              'description': raw.get('description'), 'owner': raw.get('owner'),
                              'official_status': 'pending_review', 'component': COMPONENT,
                              'releases': {}, 'tags': {}, 'documents': {},
                              'coverage': {'default_branch_only': True, 'release_history_complete': False,
                                           'tag_history_complete': False, 'technical_document_contents_complete': False,
                                           'code_executed': False}}}
        state['snapshot']['coverage']['observed_ref'] = scope.get('ref') or raw.get('default_branch')
        state['snapshot']['coverage']['default_branch_only'] = not bool(scope.get('ref'))
        return _result(state, requester)
    repository = _repo(requester, state['repo_raw'])
    snap, phase = state['snapshot'], state['phase']
    if phase == 'commits':
        commits = repository.get_commits(sha=scope.get('ref') or repository.default_branch).get_page(0)
        rows = [_returned_data(row) for row in commits]
        snap['commits'] = [{'sha': row['sha'], 'url': row.get('html_url'), 'message': row.get('commit', {}).get('message'),
                            'authored_at': row.get('commit', {}).get('author', {}).get('date')} for row in rows]
        snap['commit_sha'] = rows[0]['sha'] if rows else None
        snap['coverage']['commit_history_has_more'] = bool(_next(requester.last_response))
        snap['coverage']['commit_history_boundary'] = 'one latest page on observed ref; not all branches/history'
        state['phase'] = 'tree' if rows else 'releases'
    elif phase == 'tree':
        tree = repository.get_git_tree(snap['commit_sha'], recursive=True)
        raw = _returned_data(tree)
        blobs = [item for item in raw.get('tree', []) if item.get('type') == 'blob']
        snap['files'] = {item['path']: item['sha'] for item in blobs}
        snap['documentation'] = {p: sha for p, sha in snap['files'].items() if re.search(r'(?:^|/)(?:readme|citation)|\.(?:md|rst|adoc)$|^docs?/', p, re.I)}
        snap['benchmarks'] = {p: sha for p, sha in snap['files'].items() if re.search(r'benchmark|leaderboard|(?:^|/)(?:evals?|evaluation|results?)(?:/|\.|_)', p, re.I)}
        snap['code'] = {p: sha for p, sha in snap['files'].items() if re.search(r'\.(?:py|rs|cpp|cc|c|cu|js|ts|go|jl|sh)$', p, re.I)}
        snap['readme_sha'] = next((sha for p, sha in snap['files'].items() if re.fullmatch(r'README(?:\.[^/]+)?', p, re.I)), None)
        snap['coverage']['tree_truncated'] = bool(raw.get('truncated'))
        snap['coverage']['files_in_tree'] = len(blobs)
        state['phase'] = 'releases'
    elif phase in ('releases', 'tags'):
        page = int(state.get(phase + '_page', 0))
        collection = repository.get_releases() if phase == 'releases' else repository.get_tags()
        rows = collection.get_page(page)
        for row in rows:
            raw = _returned_data(row)
            if phase == 'releases':
                snap['releases'][str(raw['id'])] = {key: raw.get(key) for key in (
                    'id', 'tag_name', 'target_commitish', 'name', 'body', 'published_at', 'created_at',
                    'updated_at', 'draft', 'prerelease', 'html_url')}
            else:
                snap['tags'][raw['name']] = {'name': raw['name'], 'commit_sha': raw.get('commit', {}).get('sha'),
                                            'source_url': snap['source_url'] + '/releases/tag/' + quote(raw['name'], safe='')}
        next_url = _next(requester.last_response)
        snap['coverage'][phase + '_pages_read'] = page + 1
        if next_url:
            state[phase + '_page'] = page + 1
        else:
            snap['coverage']['release_history_complete' if phase == 'releases' else 'tag_history_complete'] = True
            state['phase'] = 'tags' if phase == 'releases' else 'documents'
            if phase == 'tags':
                doc_paths = sorted(snap.get('documentation', {}), key=lambda p: (not bool(re.fullmatch(r'(?:README(?:\.[^/]+)?|CITATION\.cff)', p, re.I)), p))
                code_paths=sorted(snap.get('code',{}),key=lambda p:(not bool(re.search(r'model|attention|agent|reward|train|learn',p,re.I)),len(p),p))
                code_paths=[p for p in code_paths if not re.search(r'(?:^|/)(?:tests?|examples?|docs?|__pycache__)/|(?:^|/)(?:setup|__init__)\.py$',p,re.I)]
                selected_code=code_paths[:max(0,min(3,int(scope.get('max_code_files',2))))]
                state['document_paths'] = doc_paths[:max(1, min(10, int(scope.get('max_documents', 4))))]+selected_code
                state['document_index'] = 0
                snap['coverage']['document_paths_selected'] = state['document_paths']
                snap['coverage']['documentation_files_in_tree'] = len(doc_paths)
                snap['coverage']['implementation_paths_selected']=selected_code
    elif phase == 'documents':
        index = int(state.get('document_index', 0))
        paths = state.get('document_paths', [])
        if index < len(paths):
            path = paths[index]
            file = repository.get_contents(path, ref=snap['commit_sha'])
            raw = _returned_data(file)
            if raw.get('encoding') == 'base64' and raw.get('size', 0) <= 180_000:
                text = file.decoded_content.decode('utf-8')
                expected=snap.get('files',{}).get(path)
                if expected and raw.get('sha')!=expected:
                    raise acquisition.AcquisitionError('Pinned tree/content blob identity mismatch',code='github_blob_mismatch')
                snap['documents'][path] = {'text': text, 'blob_sha': raw['sha'],
                    'source_url': snap['source_url'] + '/blob/' + snap['commit_sha'] + '/' + quote(path, safe='/'),
                    'locator': {'commit_sha': snap['commit_sha'], 'path': path, 'line_start': 1, 'line_end': len(text.splitlines())},
                    'api_raw_sha256': requester.last_response.get('raw_sha256'), 'api_raw_path': requester.last_response.get('raw_path')}
            else:
                snap['coverage'].setdefault('unread_document_paths', []).append({'path': path, 'reason': 'size_or_encoding_boundary'})
            state['document_index'] = index + 1
        if state.get('document_index', 0) >= len(paths):
            state['phase'] = 'done'
            snap['observed_at'] = _now()
            snap['coverage']['documents_read'] = len(snap['documents'])
    elif phase != 'done':
        raise acquisition.AcquisitionError('Unknown monitor checkpoint phase', code='invalid_cursor')
    return _result(state, requester, exhausted=state['phase'] == 'done')


def _event(kind, current, payload, source_url=None, version=None, quote_text=None, locator=None):
    return {'event_type': kind, 'event_key': _hash([current['repository_id'], kind, payload]),
            'payload': payload, 'source_url': source_url or current['source_url'],
            'version': version or current.get('commit_sha'),
            'evidence': {'quote': quote_text or json.dumps(payload, ensure_ascii=False),
                         'locator': locator or {'type': 'github_api', 'repository_id': current['repository_id'],
                                                'snapshot_observed_at': current.get('observed_at')}},
            'importance_status': 'requires_technical_review'}


def compare_snapshots(previous, current):
    if not previous:
        return [_event('initial_observation', current, {'repository_id': current['repository_id'],
                       'commit_sha': current.get('commit_sha'), 'baseline_only': True})]
    if previous['repository_id'] != current['repository_id']:
        raise ValueError('Cannot compare different stable repository identities')
    events = []
    for key in ('archived', 'disabled', 'default_branch', 'license', 'full_name'):
        if previous.get(key) != current.get(key):
            events.append(_event('maintenance_state_changed', current, {'field': key, 'before': previous.get(key), 'after': current.get(key)}))
    if previous.get('commit_sha') != current.get('commit_sha'):
        events.append(_event('default_branch_commit_changed', current, {'before': previous.get('commit_sha'), 'after': current.get('commit_sha'),
                             'recent_commits': current.get('commits', [])},
                             source_url=current['source_url'] + '/commit/' + (current.get('commit_sha') or ''),
                             quote_text=(current.get('commits') or [{}])[0].get('message') or 'Default-branch commit SHA changed'))
    for release_id, release in current.get('releases', {}).items():
        prior = previous.get('releases', {}).get(release_id)
        if prior != release:
            events.append(_event('release_published' if prior is None else 'release_updated', current,
                                 {'before': prior, 'after': release}, source_url=release.get('html_url'),
                                 version=release.get('tag_name'), quote_text=(release.get('name') or '') + '\n' + (release.get('body') or '')[:1200]))
    for name, tag in current.get('tags', {}).items():
        prior = previous.get('tags', {}).get(name)
        if prior != tag:
            events.append(_event('tag_created' if prior is None else 'tag_retargeted', current,
                                 {'name': name, 'before': prior, 'after': tag}, source_url=tag.get('source_url'), version=name))
    if current.get('coverage', {}).get('tag_history_complete') and previous.get('coverage', {}).get('tag_history_complete'):
        for name in sorted(set(previous.get('tags', {})) - set(current.get('tags', {}))):
            events.append(_event('tag_removed', current, {'name': name, 'before': previous['tags'][name], 'after': None}, version=name))
    if current.get('coverage', {}).get('release_history_complete') and previous.get('coverage', {}).get('release_history_complete'):
        for release_id in sorted(set(previous.get('releases', {})) - set(current.get('releases', {}))):
            events.append(_event('release_removed', current, {'before': previous['releases'][release_id], 'after': None}))
    for field, kind in (('documentation', 'technical_document_changed'), ('benchmarks', 'benchmark_asset_changed'), ('code', 'code_asset_changed')):
        before, after = previous.get(field, {}), current.get(field, {})
        paths = sorted(set(before) | set(after))
        changed = [{'path': path, 'before': before.get(path), 'after': after.get(path)} for path in paths
                   if before.get(path) != after.get(path) and not (path not in after and current.get('coverage', {}).get('tree_truncated'))]
        if changed:
            events.append(_event(kind, current, {'changes': changed,
                'deletion_interpretation': 'incomplete_tree_cannot_prove_deletion' if current.get('coverage', {}).get('tree_truncated') else 'complete_returned_tree'},
                locator={'type': 'github_tree', 'commit_sha': current.get('commit_sha'), 'paths': [row['path'] for row in changed]}))
    return events


def associate(document, paper_metadata):
    """Corroborate links, never infer authorship/IP from matching names or stars."""
    metadata = document.get('metadata', document)
    repository_url = document.get('source_url') or metadata.get('source_url')
    try:
        name = _repository_name({'url': repository_url})
    except acquisition.AcquisitionError:
        return []
    canonical = 'https://github.com/' + name
    arxiv = re.sub(r'v\d+$', '', str(paper_metadata.get('arxiv_id') or ''))
    doi = str(paper_metadata.get('doi') or '').casefold().removeprefix('https://doi.org/').strip()
    sections = document.get('sections', [])
    if not sections and document.get('documents'):
        sections = [{'heading': p, 'text': row.get('text', ''), 'locator': row.get('locator', {})} for p, row in document['documents'].items()]
    signals = []
    for section in sections:
        text = section.get('text', '')
        for identifier, label in ((arxiv, 'arxiv_identifier'), (doi, 'doi')):
            if not identifier:
                continue
            suffix = r'(?!\d)' if label == 'arxiv_identifier' else r'(?![A-Za-z0-9_/.-])'
            match = re.search(re.escape(identifier) + suffix, text, re.I)
            if match:
                begin=max(0,match.start()-100)
                quote_text = text[begin:min(len(text), match.end() + 100)]
                signals.append({'signal': label, 'source_url': section.get('locator',{}).get('source_url') or repository_url, 'quote': quote_text,
                                'raw_sha256':hashlib.sha256(text.encode()).hexdigest(),
                                'locator': {**section.get('locator', {}), 'section': section.get('heading'),
                                            'char_start':begin,'line_start':text[:begin].count('\n')+1,
                                            'line_end':text[:begin+len(quote_text)].count('\n')+1}})
    repo_cites_paper = bool(signals)
    explicit_own_code = False
    from .code_link_validation import availability,implementation_signals,reference_kind,VERSION
    reference_type=None
    for link in paper_metadata.get('code_links', []) + paper_metadata.get('links', []):
        url = link.get('url', '').rstrip('/')
        if url.casefold().removesuffix('.git') != canonical.casefold():
            continue
        context = link.get('context') or link.get('quote') or link.get('text', '')
        reference_type=reference_kind(link) or reference_type
        own = not reference_kind(link) and bool(re.search(r'\bour (?:source )?code\b|code (?:for|of) (?:this|our) (?:paper|work)|\bthe code we used to (?:train and evaluate|train|evaluate) our models is (?:publicly )?available\b|code (?:is|and models are|and kernels are) (?:publicly )?available|code availability[.:]|官方(?:代码|实现)|本文(?:代码|实现)', context, re.I))
        explicit_own_code |= own
        signals.append({'signal': 'paper_explicit_repository_link', 'source_url': paper_metadata.get('source_url'),
                        'quote': context or canonical, 'locator': link.get('locator', {}), 'explicit_own_code': own})
    if not signals:
        return []
    third_party = any(re.search(r'\bunofficial\s+(?:re[- ]?implementation|implementation|reproduction)|third[- ]party\s+(?:implementation|reproduction)|(?:my|our|an?) (?:own )?re[- ]?implementation|非官方(?:实现|复现)|第三方复现', s.get('text', '')[:2500], re.I)
                      for s in sections if re.search('readme', s.get('heading', ''), re.I))
    implementation=implementation_signals(document);unavailable,scope_evidence=availability(document)
    classification = (reference_type if reference_type and not explicit_own_code else unavailable if unavailable else
      'third_party_reproduction' if third_party and repo_cites_paper and implementation else
      'official_implementation' if repo_cites_paper and explicit_own_code and implementation else 'unverified_repository')
    signals.extend(implementation)
    if scope_evidence:signals.append(scope_evidence)
    return [{'relation_type': 'paper_repository', 'target': canonical, 'target_url': canonical,
             'paper_arxiv_id': arxiv or None, 'paper_doi': doi or None, 'classification': classification,
             'status': 'source_supported' if classification != 'unverified_repository' else 'pending_review',
             'official_implementation': classification == 'official_implementation',
             'implementation_files_verified':len(implementation),'verification_rule':VERSION,
             'signals': signals, 'evidence': signals, 'claim_type': 'author_declared_cross_link' if explicit_own_code else 'bibliographic_link',
             'note': '作者声明与代码关联不等于平台独立复现、作者身份或企业知识产权归属'}]
