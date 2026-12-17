"""Small durable public metadata requests, exact identities, sourced relations.

No model, PDF acquisition, title-based identity or inferred repository links.
Existing candidates and metadata versions are never updated by this module.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import quote, urlencode, urlsplit

import httpx
from psycopg.errors import QueryCanceled
from psycopg.types.json import Jsonb

from . import acquisition, arxiv_monitor, history, monitor_store as ms, paper_dedup, store

ROLE = 'topic_discovery'
PROVIDERS = ('arxiv', 'openalex', 'semantic_scholar')
HOSTS = {'export.arxiv.org', 'api.openalex.org', 'api.semanticscholar.org'}
BOUNDARY = 'Public metadata sample only; no complete corpus/citation graph, fulltext, model or independent code reproduction claim.'


def count_value(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def identifiers(metadata, url=''):
    external = metadata.get('externalIds') or metadata.get('identifiers') or {}
    doi = paper_dedup.normalize_doi(metadata.get('doi') or external.get('DOI') or external.get('doi'))
    arxiv = paper_dedup.normalize_arxiv(metadata.get('arxiv_id') or metadata.get('canonical_arxiv_id') or external.get('ArXiv') or external.get('arxiv') or url)
    # arXiv's registered DOI is explicit exact identity evidence.
    if not arxiv and doi and doi.startswith('10.48550/arxiv.'):
        arxiv = paper_dedup.normalize_arxiv(doi[len('10.48550/arxiv.'):])
    return {k: v for k, v in {'doi': doi, 'arxiv': arxiv}.items() if v}


def _abstract(inverted):
    if not isinstance(inverted, dict):
        return ''
    words = {i: word for word, positions in inverted.items() if isinstance(positions, list)
             for i in positions if isinstance(i, int) and 0 <= i < 10000}
    return ' '.join(words[i] for i in sorted(words))


def normalize_work(provider, raw):
    """Only source identifiers; unknown citations/code remain null."""
    if provider == 'openalex':
        source_id = raw.get('id', '')
        if not re.fullmatch(r'https://openalex.org/W\d+', source_id):
            raise ValueError('OpenAlex work identity missing')
        meta = {'doi': raw.get('doi'), 'abstract': _abstract(raw.get('abstract_inverted_index')),
                'publication_date': raw.get('publication_date'),
                'publication_date_precision': 'day' if raw.get('publication_date') else None,
                'authors': [{'name': a.get('author', {}).get('display_name')} for a in raw.get('authorships') or []],
                'citation_count': count_value(raw.get('cited_by_count')), 'openalex_id': source_id}
        # Explicit arXiv landing URLs may bind a work; conflicting IDs block reuse.
        arxiv_ids = {paper_dedup.normalize_arxiv(loc.get('landing_page_url'))
                     for loc in raw.get('locations') or []}
        arxiv_ids.discard(None)
        if len(arxiv_ids) == 1:
            meta['arxiv_id'] = next(iter(arxiv_ids))
        if len(arxiv_ids) > 1:
            meta['identity_conflict'] = sorted(arxiv_ids)
        title = raw.get('title') or raw.get('display_name') or source_id
    elif provider == 'semantic_scholar':
        source_id = raw.get('paperId', '')
        if not re.fullmatch(r'[a-fA-F0-9]{40}', source_id):
            raise ValueError('Semantic Scholar paper identity missing')
        meta = {'externalIds': raw.get('externalIds') or {}, 'abstract': raw.get('abstract') or '',
                'authors': [{'name': a.get('name')} for a in raw.get('authors') or []],
                'publication_date': raw.get('publicationDate'), 'year': raw.get('year'),
                'citation_count': count_value(raw.get('citationCount')), 'semantic_scholar_id': source_id}
        title = raw.get('title') or source_id
    else:
        raise ValueError('Unsupported provider')
    ids = identifiers(meta)
    meta.update({'doi': ids.get('doi'), 'arxiv_id': ids.get('arxiv'), 'identifiers': ids,
                 'metadata_source': provider, 'external_source_id': source_id,
                 'content_status': 'metadata_only', 'code_url': None,
                 'publication_status': 'source_reported_pending_review'})
    url = ('https://arxiv.org/abs/' + ids['arxiv'] if ids.get('arxiv') else
           'https://doi.org/' + ids['doi'] if ids.get('doi') else
           source_id if provider == 'openalex' else 'https://www.semanticscholar.org/paper/' + source_id)
    return {'url': url, 'title': title, 'kind': 'paper', 'metadata': meta}


def failure_reason(status, body):
    text = body.decode('utf-8', errors='replace')[:1000]
    required = bool(re.search(r'(?:api.?key|authentication|unauthorized|credentials)', text, re.I))
    if status in (401, 403) and required:
        return 'required_key_or_authorization'
    return {401: 'unauthorized', 403: 'access_forbidden', 429: 'rate_limited',
            503: 'upstream_unavailable'}.get(status, 'http_' + str(status))


def fetch_public(job_id, provider, url, latest=False):
    """One bounded anonymous GET; cache success and honor upstream cooldowns.

    No key is read/sent, no paid endpoint or retry storm, redirects are refused.
    Provider lock is shared with existing acquisition workers.
    """
    parts = urlsplit(url)
    if parts.scheme != 'https' or parts.hostname not in HOSTS or parts.username or parts.password:
        raise ValueError('Unsupported public metadata endpoint')
    request_key = ms.digest(url)
    cached = store.one("""SELECT * FROM topic_external_requests WHERE request_key=%s
        AND checked_at>now()-interval '12 hours' AND status='ok' ORDER BY checked_at DESC LIMIT 1""", (request_key,))
    if cached and not latest:
        return dict(cached, cached=True)
    result = {'id': store.identifier(), 'job_id': job_id, 'provider': provider, 'request_key': request_key,
              'source_url': url, 'status': 'failed', 'http_status': None, 'reason': None,
              'retry_after': None, 'response_sha256': None, 'response': {}, 'cached': False}
    provider_key, interval = acquisition._provider(url)
    try:
        with acquisition._provider_lock(provider_key) as state_path:
            state = json.loads(state_path.read_text('utf-8')) if state_path.exists() else {}
            delay = float(state.get('next_at', 0)) - time.time()
            if delay > 10:
                result.update(status='waiting', reason='provider_cooldown', retry_after=int(delay) + 1)
            else:
                if delay > 0:
                    time.sleep(delay)
                try:
                    with httpx.Client(timeout=20, follow_redirects=False, trust_env=False,
                                      headers={'User-Agent': 'ResearchTechnologyMetadata/1.0', 'Accept': 'application/json, application/atom+xml'}) as client:
                        with client.stream('GET', url) as response:
                            chunks = []; size = 0
                            for chunk in response.iter_bytes():
                                size += len(chunk)
                                if size > 4_000_000:
                                    raise ValueError('metadata_response_byte_budget')
                                chunks.append(chunk)
                            body = b''.join(chunks)
                            result.update(http_status=response.status_code, response_sha256=hashlib.sha256(body).hexdigest())
                            if response.status_code == 200:
                                if provider == 'arxiv':
                                    parsed = arxiv_monitor.parse_feed(body, source_url=url, is_rss=False)
                                    result['response'] = {'candidates': parsed['candidates'], 'unparsed_entries': parsed['unparsed_entries']}
                                else:
                                    parsed = json.loads(body)
                                    if not isinstance(parsed, dict) or parsed.get('error'):
                                        raise ValueError('invalid_provider_metadata_response')
                                    result['response'] = parsed
                                result['status'] = 'ok'
                            else:
                                result['reason'] = failure_reason(response.status_code, body)
                                if response.status_code in (403, 429, 503):
                                    result['retry_after'] = max(60, acquisition._retry_delay(response.headers.get('retry-after', '60')))
                finally:
                    state_path.write_text(json.dumps({'next_at': time.time() + max(interval, result['retry_after'] or 0)}), 'utf-8')
    except acquisition.AcquisitionError as exc:
        result.update(status='waiting', reason=exc.code, retry_after=exc.retry_after)
    except Exception as exc:
        # Exception strings may contain host paths; expose only class and fixed reason.
        result['status'] = 'failed'
        result['reason'] = 'request_or_parse_failed:' + type(exc).__name__
    store.one('''INSERT INTO topic_external_requests(id,job_id,provider,request_key,source_url,status,
        http_status,reason,retry_after,response_sha256,response) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id''',
        tuple(result[k] for k in ('id','job_id','provider','request_key','source_url','status','http_status','reason','retry_after','response_sha256')) + (Jsonb(result['response']),))
    return result


def _canonical(conn, candidate_id):
    row = conn.execute("SELECT canonical_candidate_id FROM paper_work_aliases WHERE alias_candidate_id=%s AND status='resolved'", (candidate_id,)).fetchone()
    return row['canonical_candidate_id'] if row else candidate_id


def existing_candidate(conn, candidate, provider):
    """Reuse persisted exact claims and source bindings; ambiguous DOI never merges."""
    meta = candidate['metadata']; ids = identifiers(meta, candidate['url'])
    if meta.get('identity_conflict'):
        return None, 'identity_conflict_needs_review'
    source_id = meta.get('external_source_id') or ids.get('arxiv')
    prior = conn.execute('''SELECT candidate_id FROM topic_external_observations
        WHERE provider=%s AND source_id=%s AND candidate_id IS NOT NULL ORDER BY checked_at LIMIT 1''', (provider, source_id)).fetchone()
    if prior:
        return _canonical(conn, prior['candidate_id']), 'existing_source_identity'
    keys = [ms.identity(candidate)[0]]
    if ids.get('arxiv'):
        keys.append('arxiv:' + ids['arxiv'])
    matches = conn.execute('SELECT id,candidate_key,metadata FROM research_candidates WHERE candidate_key=ANY(%s)', (keys,)).fetchall()
    for kind, value in ids.items():
        matches += conn.execute('''SELECT DISTINCT c.id,c.candidate_key,c.metadata FROM paper_identifier_claims p
            JOIN research_candidates c ON c.id=p.candidate_id WHERE p.identifier_type=%s AND p.identifier_value=%s''', (kind, value)).fetchall()
    # Identifier claims cover historical versions; legacy sources not yet claimed
    # use the established indexed identifier search, never title matching.
    if ids.get('doi'):
        doi = ids['doi']
        matches += conn.execute('''SELECT id,candidate_key,metadata FROM research_candidates
            WHERE kind='paper' AND lower(COALESCE(metadata->>'doi',metadata->>'DOI'))=ANY(%s)''',
            ([doi, 'https://doi.org/' + doi, 'doi:' + doi],)).fetchall()
        if not matches:
            # Legacy identifiers can occur only in an old version. A bounded
            # read must finish before declaring a DOI-bearing work new.
            try:
                with conn.transaction():
                    conn.execute("SET LOCAL statement_timeout='4000ms'")
                    matches += conn.execute('''SELECT DISTINCT c.id,c.candidate_key,c.metadata
                        FROM candidate_versions v JOIN research_candidates c ON c.id=v.candidate_id
                        WHERE c.kind='paper' AND lower(regexp_replace(trim(COALESCE(v.metadata->>'doi',v.metadata->>'DOI')),
                        '^(doi:\\s*)?(https?://(dx\\.)?doi\\.org/)?','','i'))=%s''', (doi,)).fetchall()
                    conn.execute("SET LOCAL statement_timeout='0'")
            except QueryCanceled:
                return None, 'identity_lookup_incomplete'
    roots = {_canonical(conn, row['id']) for row in matches}
    known_arxiv = {paper_dedup.normalize_arxiv(row['candidate_key']) or identifiers(row['metadata']).get('arxiv') for row in matches}
    known_arxiv.discard(None)
    if len(roots) > 1 or len(known_arxiv) > 1 or (ids.get('arxiv') and known_arxiv and ids['arxiv'] not in known_arxiv):
        return None, 'identity_conflict_needs_review'
    return (next(iter(roots)), 'existing_exact_identity') if roots else (None, 'new')


def save_work(task, provider, candidate, receipt):
    meta = candidate['metadata']; ids = identifiers(meta, candidate['url'])
    with store.connection() as conn:
        candidate_id, state = existing_candidate(conn, candidate, provider)
    if state == 'new':
        saved = ms.save_page({'id': task['id'], 'scope': task['payload']},
                            {'candidates': [candidate], 'coverage': {'endpoint': receipt['source_url'], 'metadata_only': True}})[0]
        candidate_id = saved['candidate_id']
        # Persist exact claims for the new source, preserving every prior version.
        with store.connection() as conn:
            claims = paper_dedup.collect_claims([{'id': candidate_id, 'kind': 'paper', 'candidate_key': saved['candidate_key'],
                'canonical_url': candidate['url'], 'metadata': meta}], [])
            for claim in claims:
                conn.execute('''INSERT INTO paper_identifier_claims(id,claim_key,candidate_id,version_id,identifier_type,identifier_value,evidence)
                    VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(claim_key) DO NOTHING''',
                    (store.identifier(), claim['claim_key'], candidate_id, None, claim['identifier_type'], claim['identifier_value'], Jsonb(claim['evidence'])))
        state = 'new_metadata_only' if saved['is_new'] else 'existing_source_identity'
    source_id = meta.get('external_source_id') or ids.get('arxiv') or ms.identity(candidate)[0]
    observation_key = ms.digest([task['id'], provider, source_id, meta])
    store.one('''INSERT INTO topic_external_observations(id,observation_key,job_id,candidate_id,provider,source_id,source_url,identifiers,metadata,status)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(observation_key) DO NOTHING RETURNING id''',
        (store.identifier(), observation_key, task['id'], candidate_id, provider, source_id, receipt['source_url'], Jsonb(ids), Jsonb(meta), state))
    return {'candidate_id': candidate_id, 'state': state, 'title': candidate['title'], 'provider': provider, 'source_id': source_id}


def save_relation(task_id, candidate_id, provider, relation_type, target, receipt, locator):
    target_id = target.get('id') or target.get('paperId')
    if not target_id or not candidate_id:
        return
    pattern = r'https://openalex.org/W\d+' if provider == 'openalex' else r'[a-fA-F0-9]{40}'
    if not re.fullmatch(pattern, str(target_id)):
        return
    target_data = {'id': target_id, 'title': target.get('title') or target.get('display_name'),
                   'identifiers': identifiers(target), 'citation_count': count_value(target.get('citationCount', target.get('cited_by_count'))),
                   'url': target_id if provider == 'openalex' else 'https://www.semanticscholar.org/paper/' + target_id}
    evidence = {'source_url': receipt['source_url'], 'response_sha256': receipt.get('response_sha256'),
                'locator': locator, 'provider_target_id': target_id, 'boundary': 'Provider-reported directed citation edge; no influence/quality inference.'}
    key = ms.digest([candidate_id, provider, relation_type, target_id, receipt.get('response_sha256')])
    store.one('''INSERT INTO topic_paper_relations(id,relation_key,candidate_id,relation_type,provider,target_id,target,source_url,evidence,job_id)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(relation_key) DO NOTHING RETURNING id''',
        (store.identifier(), key, candidate_id, relation_type, provider, target_id, Jsonb(target_data), receipt['source_url'], Jsonb(evidence), task_id))


def search_urls(query, limit, latest):
    phrase = re.sub(r'["\\\x00-\x1f]', ' ', query).strip()
    return {
        'arxiv': 'https://export.arxiv.org/api/query?' + urlencode({'search_query': 'all:"' + phrase + '"', 'start': 0, 'max_results': limit,
                    'sortBy': 'submittedDate' if latest else 'relevance', 'sortOrder': 'descending'}),
        'openalex': 'https://api.openalex.org/works?' + urlencode({'search': query, 'per-page': limit,
                    **({'sort': 'publication_date:desc'} if latest else {})}),
        'semantic_scholar': 'https://api.semanticscholar.org/graph/v1/paper/search?' + urlencode({'query': query, 'limit': limit,
                    'fields': 'paperId,title,abstract,authors,externalIds,publicationDate,year,citationCount',
                    **({'year': str(datetime.now(timezone.utc).year)} if latest else {})})}


def _receipt_summary(receipt):
    return {k: receipt.get(k) for k in ('id','provider','source_url','status','http_status','reason','retry_after','cached','response_sha256')}


def discover_search(task):
    payload = task['payload']; cursor = dict(task.get('cursor') or {}); receipts = cursor.setdefault('sources', [])
    items = cursor.setdefault('items', []); finished = set(cursor.get('finished_providers', []))
    for provider, url in search_urls(payload['external_query'], payload['max_results'], payload['latest']).items():
        if provider in finished:
            continue
        receipt = fetch_public(task['id'], provider, url, payload['latest']); receipts.append(_receipt_summary(receipt))
        if receipt['status'] == 'ok':
            raw_items = receipt['response'].get('candidates' if provider == 'arxiv' else 'results' if provider == 'openalex' else 'data', [])
            for raw in raw_items[:payload['max_results']]:
                try:
                    candidate = raw if provider == 'arxiv' else normalize_work(provider, raw)
                    item = save_work(task, provider, candidate, receipt); items.append(item)
                    if provider == 'openalex':
                        for index, target in enumerate(raw.get('referenced_works') or []):
                            save_relation(task['id'], item['candidate_id'], provider, 'reference', {'id': target}, receipt, {'field': 'referenced_works', 'index': index, 'work_id': raw['id']})
                except ValueError as exc:
                    items.append({'provider': provider, 'state': 'parse_gap', 'reason': type(exc).__name__})
        if receipt['status'] == 'ok' or receipt['reason'] in ('required_key_or_authorization', 'access_forbidden', 'unauthorized'):
            finished.add(provider)
        cursor['finished_providers'] = sorted(finished)
        store.one('UPDATE pipeline_queue SET cursor=%s,heartbeat=now() WHERE id=%s RETURNING id', (Jsonb(cursor), task['id']))
    cursor['boundary'] = BOUNDARY
    return cursor


def discover_relations(task):
    row = store.one('SELECT * FROM research_candidates WHERE id=%s', (task['payload']['candidate_id'],))
    if not row:
        raise ValueError('paper_not_found')
    with store.connection() as conn:
        cid = _canonical(conn, row['id'])
    row = store.one('SELECT * FROM research_candidates WHERE id=%s', (cid,))
    ids = identifiers(row['metadata'], row['canonical_url']); limit = task['payload']['max_results']; latest = task['payload']['latest']
    observed = store.rows('SELECT provider,source_id FROM topic_external_observations WHERE candidate_id=%s ORDER BY checked_at DESC', (cid,))
    oa = next((r['source_id'] for r in observed if r['provider'] == 'openalex'), None)
    s2 = next((r['source_id'] for r in observed if r['provider'] == 'semantic_scholar'), None)
    receipts = []; work_id = oa or ('https://doi.org/' + ids['doi'] if ids.get('doi') else None)
    if work_id:
        receipt = fetch_public(task['id'], 'openalex', 'https://api.openalex.org/works/' + quote(work_id, safe=':/'), latest)
        receipts.append(_receipt_summary(receipt))
        if receipt['status'] == 'ok':
            raw = receipt['response']; saved = save_work(task, 'openalex', normalize_work('openalex', raw), receipt)
            if saved['candidate_id'] == cid:
                for index, target in enumerate(raw.get('referenced_works') or []):
                    save_relation(task['id'], cid, 'openalex', 'reference', {'id': target}, receipt, {'field': 'referenced_works', 'index': index})
                oa = raw['id']
    if oa:
        url = 'https://api.openalex.org/works?' + urlencode({'filter': 'cites:' + oa.rsplit('/', 1)[-1], 'per-page': limit})
        receipt = fetch_public(task['id'], 'openalex', url, latest); receipts.append(_receipt_summary(receipt))
        if receipt['status'] == 'ok':
            for index, raw in enumerate(receipt['response'].get('results') or []):
                save_relation(task['id'], cid, 'openalex', 'cited_by', raw, receipt, {'field': 'results', 'index': index, 'cites_filter': oa})
    s2 = s2 or ('ARXIV:' + ids['arxiv'] if ids.get('arxiv') else 'DOI:' + ids['doi'] if ids.get('doi') else None)
    if s2:
        for endpoint, relation, field in (('references', 'reference', 'citedPaper'), ('citations', 'cited_by', 'citingPaper')):
            url = 'https://api.semanticscholar.org/graph/v1/paper/' + quote(s2, safe=':') + '/' + endpoint + '?' + urlencode({'limit': limit, 'fields': 'paperId,title,externalIds,citationCount'})
            receipt = fetch_public(task['id'], 'semantic_scholar', url, latest); receipts.append(_receipt_summary(receipt))
            if receipt['status'] == 'ok':
                for index, raw in enumerate(receipt['response'].get('data') or []):
                    save_relation(task['id'], cid, 'semantic_scholar', relation, raw.get(field) or {}, receipt, {'field': 'data.' + field, 'index': index, 'paper_identifier': s2})
    return {'sources': receipts, 'candidate_id': cid, 'reason': None if receipts else 'missing_exact_provider_identifiers', 'boundary': BOUNDARY}


def enqueue(query='', topic_id=None, latest=False, min_local_results=20, max_results=5, candidate_id=None):
    from . import topic_search
    query = str(query).strip()[:500]
    if not query and not topic_id and not candidate_id:
        raise ValueError('query, topic_id or candidate_id required')
    local_count = 0; external_query = query
    if not candidate_id:
        found = topic_search.search(query=query, topic_id=topic_id, limit=1)
        local_count = found['total']
        if local_count >= min_local_results and not latest:
            return {'status': 'local_sufficient', 'job_id': None, 'local_count': local_count, 'network_requests': 0}
        resolved = topic_search.resolve_query(query, topic_id=topic_id)
        # Search engine supplies bilingual, deterministic expansion; no LLM translation.
        if isinstance(resolved, dict):
            external_query = resolved.get('external_query') or query
        if not external_query:
            external_query = str(topic_id).replace('_', ' ')
    elif not store.one("SELECT id FROM research_candidates WHERE id=%s AND kind='paper'", (candidate_id,)):
        raise ValueError('paper_not_found')
    payload = {'query': query, 'external_query': external_query, 'topic_id': topic_id, 'latest': bool(latest),
               'candidate_id': candidate_id, 'max_results': max(1, min(10, int(max_results))), 'local_count': local_count,
               'priority': 'user_requested', 'metadata_only': True, 'no_fulltext': True, 'no_models': True}
    # Repeated clicks share a durable job. Latest refresh has an hourly window;
    # normal supplementation reuses a daily batch and the 12-hour HTTP cache.
    window = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H' if latest else '%Y-%m-%d')
    key = 'topic-discovery:' + ms.digest([query.casefold(), topic_id, candidate_id, bool(latest), payload['max_results'], window])
    with store.connection() as conn:
        job_id = history.enqueue(conn, ROLE, 'topic_relations' if candidate_id else 'topic_metadata_discovery', key, payload)
        conn.execute("""INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role)
            VALUES(%s,'backfill','pipeline_managed','metadata',%s,%s,%s) ON CONFLICT(id) DO NOTHING""",
            (job_id, Jsonb(payload), Jsonb({'metadata_only': True, 'max_results_per_provider': payload['max_results']}), ROLE))
    return {'status': 'queued', 'job_id': job_id, 'local_count': local_count, 'metadata_only': True, 'boundary': BOUNDARY}


def job_status(job_id):
    return store.one('''SELECT id,kind,state,payload,cursor,error,retry_count,created_at,completed_at,heartbeat,next_run_at
        FROM pipeline_queue WHERE id=%s AND role=%s''', (job_id, ROLE))


def relations(candidate_id, limit=50):
    from .topic_search import verified_code_link
    with store.connection() as conn:
        cid = _canonical(conn, candidate_id)
        row = conn.execute("SELECT id,candidate_key,metadata,canonical_url FROM research_candidates WHERE id=%s AND kind='paper'", (cid,)).fetchone()
        if not row:
            return None
        keys = [row['candidate_key']] + [r['candidate_key'] for r in conn.execute('''SELECT c.candidate_key FROM paper_work_aliases p
            JOIN research_candidates c ON c.id=p.alias_candidate_id WHERE p.canonical_candidate_id=%s AND p.status='resolved' ''', (cid,)).fetchall()]
        links = conn.execute('SELECT status,repository_key,evidence,signals,created_at FROM paper_code_links WHERE paper_key=ANY(%s)', (keys,)).fetchall()
        observed = conn.execute('SELECT provider,source_id,source_url,metadata,checked_at FROM topic_external_observations WHERE candidate_id=%s ORDER BY checked_at DESC LIMIT 30', (cid,)).fetchall()
        edges = conn.execute('''SELECT DISTINCT ON (provider,relation_type,target_id) relation_type,provider,target,evidence,checked_at
            FROM topic_paper_relations WHERE candidate_id=%s ORDER BY provider,relation_type,target_id,checked_at DESC LIMIT %s''', (cid, min(200, max(1, int(limit))))).fetchall()
    code = []
    for link in links:
        status = link['status']; key = link['repository_key']
        url = 'https://github.com/' + key[len('github-name:'):] if re.fullmatch(r'github-name:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', key) else None
        verified = verified_code_link(link)
        code.append({'status': status, 'code_url': verified['code_url'] if verified else None,
                     'unverified_url': None if verified else url, 'evidence': link['evidence'],
                     'verified': bool(verified), 'verification_status': 'source_supported_implementation' if verified else 'insufficient_implementation_evidence',
                     'verification_boundary': verified['code_verification_boundary'] if verified else 'Original source status retained; implementation evidence is insufficient for a verified code URL.'})
    counts = [{'provider': r['provider'], 'value': count_value(r['metadata'].get('citation_count')),
               'source_url': r['source_url'], 'checked_at': r['checked_at']} for r in observed if count_value(r['metadata'].get('citation_count')) is not None]
    return {'candidate_id': cid, 'citation_count': counts[0]['value'] if counts else None, 'citation_count_evidence': counts,
            'references': [e for e in edges if e['relation_type'] == 'reference'], 'cited_by': [e for e in edges if e['relation_type'] == 'cited_by'],
            'code': code, 'code_url': next((c['code_url'] for c in code if c['verified']), None),
            'status': 'cached_sample' if edges or counts or code else 'not_fetched', 'complete': False,
            'network_requests': 0, 'boundary': BOUNDARY}


def process_once(owner='topic-discovery'):
    task = history.claim_pipeline(ROLE, owner)
    if not task:
        return None
    try:
        cursor = discover_relations(task) if task['kind'] == 'topic_relations' else discover_search(task)
        last_source = {s['source_url']: s for s in cursor.get('sources', [])}
        failed = [s for s in last_source.values() if s['status'] != 'ok']
        retryable = [s for s in failed if s['status'] == 'waiting' or s.get('http_status') in (429, 503)
                     or str(s.get('reason', '')).startswith('request_or_parse_failed:')]
        if retryable and task['retry_count'] < 2:
            retry = task['retry_count'] + 1
            delay = min(86400, max([300] + [s.get('retry_after') or 0 for s in retryable]))
            store.one('UPDATE pipeline_queue SET retry_count=%s WHERE id=%s RETURNING id', (retry, task['id']))
            history.task_update(task, 'retry_wait', cursor, {'code': 'provider_retry_wait', 'sources': retryable}, delay=delay)
            return {'id': task['id'], 'state': 'retry_wait', 'retry_after': delay, 'sources': cursor.get('sources', [])}
        state = 'completed_with_gaps' if failed or cursor.get('reason') else 'completed'
        store.one('''UPDATE pipeline_queue SET state=%s,cursor=%s,claimed_by=NULL,error=NULL,heartbeat=now(),completed_at=now()
            WHERE id=%s RETURNING id''', (state, Jsonb(cursor), task['id']))
        store.one("UPDATE research_jobs SET status=%s,stage='done',updated_at=now() WHERE id=%s RETURNING id", (state, task['id']))
        return {'id': task['id'], 'state': state, 'sources': cursor.get('sources', [])}
    except Exception as exc:
        retry = task['retry_count'] + 1
        store.one('UPDATE pipeline_queue SET retry_count=%s WHERE id=%s RETURNING id', (retry, task['id']))
        history.task_update(task, 'retry_wait' if retry < 3 else 'needs_review', error={'code': type(exc).__name__}, delay=300)
        return {'id': task['id'], 'state': 'retry_wait' if retry < 3 else 'needs_review', 'reason': type(exc).__name__}
