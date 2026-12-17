"""Append-only discovery provenance; metadata storage precedes deep selection."""
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit

from psycopg.types.json import Jsonb
from . import store


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def identity(candidate):
    meta = candidate.get('metadata', {})
    url = candidate['url']
    arxiv_id = meta.get('arxiv_id') or meta.get('id') or ''
    if not arxiv_id:
        from .acquisition import _arxiv_id
        arxiv_id = _arxiv_id(url) or ''
    match = re.search(r'(\d{4}\.\d{4,5}|[a-z-]+/\d{7})(v\d+)?$', str(arxiv_id))
    if match:
        return 'arxiv:' + match[1], match[2] or 'version_unknown'
    repo_id = meta.get('repository_id') or meta.get('repo_id')
    if repo_id:
        return 'github:' + str(repo_id), str(meta.get('commit_sha') or meta.get('pushed_at') or 'version_unknown')
    parts = urlsplit(url)
    canonical = urlunsplit((parts.scheme, parts.netloc.lower(), parts.path.rstrip('/'), parts.query, ''))
    return 'url:' + digest(canonical), str(meta.get('version') or 'version_unknown')


def add_event(conn, event_type, subject_key, job_id, monitor_id, source_url, version, evidence, payload,
              candidate_id=None, snapshot_id=None, event_key=None):
    key = event_key or digest([event_type, subject_key, version, payload])
    return conn.execute('''INSERT INTO monitor_change_events(id,event_key,event_type,subject_key,candidate_id,
        snapshot_id,monitor_id,job_id,source_url,version,evidence,payload)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(event_key) DO NOTHING RETURNING id''',
        (store.identifier(), key, event_type, subject_key, candidate_id, snapshot_id, monitor_id,
         job_id, source_url, version, Jsonb(evidence), Jsonb(payload))).fetchone()


def register(name, provider, config, interval_seconds=86400, source_id=None):
    if provider=='github_repository' and config.get('url'):
        # Discovery run IDs are evidence, not a new subscription identity. Keep
        # the original configuration rather than scheduling the same repo daily
        # again whenever an organization is listed in a later cycle.
        normalized=config['url'].rstrip('/').casefold().removesuffix('.git')
        existing=store.one("""SELECT * FROM monitor_subscriptions WHERE provider='github_repository'
            AND source_id IS NOT DISTINCT FROM %s
            AND regexp_replace(lower(rtrim(config->>'url','/')),'[.]git$','')=%s
            ORDER BY created_at LIMIT 1""",(source_id,normalized))
        if existing:
            return existing
    key = digest([provider, source_id, config])
    return store.one('''INSERT INTO monitor_subscriptions(id,identity_key,name,provider,source_id,config,interval_seconds)
        VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(identity_key) DO UPDATE SET updated_at=now() RETURNING *''',
        (store.identifier(), key, name, provider, source_id, Jsonb(config), interval_seconds))


def schedule_due(priority_id=None):
    """Database row locks prevent duplicate runs; intervals are never tied to chat."""
    with store.connection() as conn:
        due = conn.execute('''SELECT * FROM monitor_subscriptions WHERE enabled AND active_job_id IS NULL
            AND next_due_at<=now() ORDER BY CASE WHEN id=%s THEN 0 ELSE 1 END,next_due_at FOR UPDATE SKIP LOCKED LIMIT 8''', (priority_id,)).fetchall()
        for monitor in due:
            job_id = store.identifier()
            scope = dict(monitor['config'], provider=monitor['provider'], monitor_id=monitor['id'], source_id=monitor['source_id'])
            if monitor['provider'] == 'arxiv_api' and scope.get('lookback_hours'):
                start = datetime.now(timezone.utc) - timedelta(hours=int(scope['lookback_hours']))
                if monitor['last_success_at']:
                    start = min(start, monitor['last_success_at'] - timedelta(hours=24))
                scope['updated_since'] = start.isoformat()
            if monitor['provider'] == 'github_search' and scope.get('discovery_days'):
                start_date = (datetime.now(timezone.utc) - timedelta(days=int(scope['discovery_days']))).date().isoformat()
                scope['query'] += ' created:>=' + start_date
            budget = {'max_items': 500, 'max_seconds': monitor['config'].get('batch_seconds', 90)}
            conn.execute("INSERT INTO research_jobs(id,mode,scope,budget) VALUES(%s,'continuous',%s,%s)",
                         (job_id, Jsonb(scope), Jsonb(budget)))
            conn.execute('INSERT INTO monitor_runs(id,monitor_id) VALUES(%s,%s)', (job_id, monitor['id']))
            conn.execute('UPDATE monitor_subscriptions SET active_job_id=%s WHERE id=%s', (job_id, monitor['id']))


def entity(conn, candidate_id, version_id, kind, key, name, relation, evidence, identifiers=None):
    # An existing entity needs no write lock just to obtain its ID. A no-op
    # UPDATE here made cross-listed batches lock common categories in opposite
    # orders and deadlock, despite their papers being distinct.
    row=conn.execute('SELECT id FROM research_entities WHERE identity_key=%s',(key,)).fetchone()
    if not row:
        row=conn.execute('''INSERT INTO research_entities(id,identity_key,entity_type,name,identifiers)
            VALUES(%s,%s,%s,%s,%s) ON CONFLICT(identity_key) DO NOTHING RETURNING id''',
            (store.identifier(),key,kind,name,Jsonb(identifiers or {}))).fetchone()
        if not row:row=conn.execute('SELECT id FROM research_entities WHERE identity_key=%s',(key,)).fetchone()
    conn.execute('''INSERT INTO research_entity_evidence(id,candidate_id,version_id,entity_id,relation_type,status,evidence)
        VALUES(%s,%s,%s,%s,%s,'source_reported_pending_review',%s) ON CONFLICT DO NOTHING''',
        (store.identifier(), candidate_id, version_id, row['id'], relation, Jsonb(evidence)))


def save_page(job, found):
    """Every match is stored even when no fulltext budget or model is available."""
    results = []
    scope = job['scope']
    with store.connection() as conn:
        publisher = conn.execute('SELECT config FROM source_registry WHERE id=%s', (scope['source_id'],)).fetchone() if scope.get('source_id') else None
        # Acquire row locks in stable work-key order, while retaining the public
        # return contract: callers receive saved entries in source input order.
        for input_position,candidate in sorted(enumerate(found.get('candidates', [])),key=lambda pair:identity(pair[1])[0]):
            key, version = identity(candidate)
            meta = candidate.get('metadata', {})
            prior = conn.execute('SELECT * FROM research_candidates WHERE candidate_key=%s FOR UPDATE', (key,)).fetchone()
            row = conn.execute('''INSERT INTO research_candidates(id,candidate_key,kind,canonical_url,title,metadata)
                VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(candidate_key) DO UPDATE SET last_seen_at=now() RETURNING *''',
                (store.identifier(), key, candidate.get('kind', 'paper'), candidate['url'], candidate.get('title') or key, Jsonb(meta))).fetchone()
            # Retrieval timestamps and matching scope are observations, not new paper versions.
            stable = {k: v for k, v in meta.items() if k not in ('raw_sha256','raw_path','fetched_at','discovered_at','matched_scope','matching_scope',
                        'retrieved_at','source_url','discovered_on','link_locator','parser','discovery_component',
                        'last_synced_at','oai_response_date','metadata_locator')}
            saved_version = conn.execute('''INSERT INTO candidate_versions(id,candidate_id,version_label,metadata_hash,metadata,source_url,disclosed_at)
                VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(candidate_id,version_label,metadata_hash)
                DO UPDATE SET metadata_hash=excluded.metadata_hash RETURNING id''',
                (store.identifier(), row['id'], version, digest(stable), Jsonb(meta), candidate['url'],
                 meta.get('version_at') or meta.get('updated') or meta.get('published'))).fetchone()['id']
            provenance = {'matching_scope': scope, 'coverage': found.get('coverage', {}), 'metadata_only': True,
                          'quote': candidate.get('title') or json.dumps(meta,ensure_ascii=False,default=str)[:1000],
                          'locator': dict(meta.get('metadata_locator') or {'type':'provider_metadata'},candidate_url=candidate['url'])}
            if publisher and publisher['config'].get('category','')[:2] in ('07','08'):
                original = publisher['config']
                entity(conn,row['id'],saved_version,'organization','source-organization:'+scope['source_id'],original['name'],
                       'official_source_links_research', {'source_url':found.get('coverage',{}).get('endpoint') or original['original_url'],
                         'original_whitelist_url':original['original_url'],'target_url':candidate['url'],
                         'quote':candidate.get('title') or candidate['url'],
                         'locator':meta.get('link_locator',{}),'claim_boundary':'Source link only; no authorship, enterprise legal identity or IP inference'})
            conn.execute('''INSERT INTO candidate_observations(id,candidate_id,version_id,monitor_id,job_id,source_url,provenance)
                VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                (store.identifier(), row['id'], saved_version, scope.get('monitor_id'), job['id'],
                 found.get('coverage', {}).get('endpoint') or candidate['url'], Jsonb(provenance)))
            if key.startswith('github:'):
                from .aliases import resolve_repository
                resolve_repository(conn,row)
            current = conn.execute('SELECT version_label FROM candidate_versions WHERE id=%s', (row['current_metadata_version'],)).fetchone() if row['current_metadata_version'] else None
            old_n = re.fullmatch(r'v(\d+)', current['version_label']) if current else None
            new_n = re.fullmatch(r'v(\d+)', version)
            promote = not (old_n and (not new_n or int(old_n[1]) > int(new_n[1])))
            if promote:
                merged = dict(row['metadata'])
                merged.update({k: v for k, v in meta.items() if v not in (None, '', [], {})})
                conn.execute('UPDATE research_candidates SET current_metadata_version=%s,metadata=%s,title=%s WHERE id=%s',
                             (saved_version, Jsonb(merged), candidate.get('title') or row['title'], row['id']))
            if not prior:
                add_event(conn, 'research_discovered', key, job['id'], scope.get('monitor_id'), candidate['url'], version,
                          provenance, {'title': candidate.get('title'), 'status': 'metadata_only'}, row['id'])
            elif current and current['version_label'] != version and version != 'version_unknown':
                add_event(conn, 'paper_version_discovered', key, job['id'], scope.get('monitor_id'), candidate['url'], version,
                          provenance, {'previous': current['version_label'], 'new': version}, row['id'])
            if prior and any(meta.get(k) and meta.get(k) != prior['metadata'].get(k) for k in ('doi','journal_reference','journal_ref')):
                add_event(conn, 'publication_metadata_changed', key, job['id'], scope.get('monitor_id'), candidate['url'], version,
                          provenance, {'doi': meta.get('doi'), 'journal_reference': meta.get('journal_reference'),
                                       'publication_status': 'requires_official_venue_verification'}, row['id'])
            authors = meta.get('authors') or []
            if isinstance(authors, str):
                authors = [{'name': authors}]
            for index, author in enumerate(authors):
                author = {'name': author} if isinstance(author, str) else author
                name = author.get('name') or author.get('author')
                if not name:
                    continue
                orcid = author.get('orcid')
                person_key = 'orcid:' + orcid if orcid else 'author-observation:' + digest([key, index, name])
                entity(conn, row['id'], saved_version, 'person', person_key, name, 'listed_author',
                       dict(provenance, locator={'field': 'authors', 'index': index}, quote=json.dumps(author, ensure_ascii=False)), {'orcid': orcid} if orcid else {})
                affiliation = author.get('affiliation')
                if affiliation:
                    entity(conn, row['id'], saved_version, 'organization', 'affiliation:' + digest(str(affiliation)),
                           str(affiliation), 'publication_time_affiliation', dict(provenance, quote=str(affiliation)))
            for category in meta.get('categories', []):
                if not isinstance(category, str):
                    continue
                entity(conn, row['id'], saved_version, 'classification', 'arxiv-category:' + category,
                       category, 'subject_classification', dict(provenance, quote=category))
            results.append({'candidate_id': row['id'], 'version_id': saved_version, 'candidate_key': key,'_input_position':input_position,
                            'candidate': candidate, 'is_new': not prior, 'version_label': version})
    results.sort(key=lambda item:item['_input_position'])
    for item in results:item.pop('_input_position')
    return results


def queue_deep(job, saved, limit):
    selected = []
    for item in saved:
        if len(selected) >= limit:
            break
        candidate = item['candidate']
        kind = candidate.get('kind')
        if kind not in ('paper', 'repository'):
            continue
        policy = job['scope'].get('fulltext_policy', {})
        terms = policy.get('keywords', [])
        text = candidate.get('title', '') + ' ' + str(candidate.get('metadata', {}).get('abstract', ''))
        from .acquisition import _ROBOTICS
        if not job['scope'].get('include_robotics', False) and _ROBOTICS.search(text):
            store.one("UPDATE research_candidates SET status='excluded_robotics_boundary' WHERE id=%s AND artifact_id IS NULL RETURNING id", (item['candidate_id'],))
            continue
        if terms and not any(term.casefold() in text.casefold() for term in terms):
            continue
        with store.connection() as conn:
            if conn.execute('SELECT 1 FROM candidate_processing WHERE version_id=%s AND task_kind=%s', (item['version_id'], 'deep_read')).fetchone():
                continue
            deep_id = store.identifier()
            scope = {'provider': 'arxiv' if kind == 'paper' else 'github', 'url': candidate['url'],
                     'candidate_id': item['candidate_id'], 'metadata_version_id': item['version_id'],
                     'follow_code': True, 'monitor_parent': job['id']}
            conn.execute("INSERT INTO research_jobs(id,mode,scope,budget) VALUES(%s,'backfill',%s,%s)",
                         (deep_id, Jsonb(scope), Jsonb({'max_items': 3, 'max_seconds': 180})))
            conn.execute('INSERT INTO candidate_processing(version_id,task_kind,job_id) VALUES(%s,%s,%s)',
                         (item['version_id'], 'deep_read', deep_id))
            conn.execute("UPDATE research_candidates SET status='awaiting_fulltext' WHERE id=%s AND artifact_id IS NULL", (item['candidate_id'],))
            selected.append(deep_id)
    return selected


def save_snapshot(job, subject_key, source_url, snapshot, events):
    stable = {k: v for k, v in snapshot.items() if k not in ('checked_at','observed_at','fetched_at','raw_responses')}
    with store.connection() as conn:
        row = conn.execute('''INSERT INTO monitor_snapshots(id,subject_key,monitor_id,job_id,fingerprint,data,source_url)
            VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(subject_key,fingerprint)
            DO UPDATE SET last_seen_at=now() RETURNING id''',
            (store.identifier(), subject_key, job['scope']['monitor_id'], job['id'], digest(stable), Jsonb(snapshot), source_url)).fetchone()
        for event in events:
            add_event(conn, event['event_type'], subject_key, job['id'], job['scope']['monitor_id'],
                      event.get('source_url') or source_url, str(event.get('version') or snapshot.get('commit_sha') or ''),
                      event.get('evidence', {}), event.get('payload', {}), snapshot_id=row['id'],
                      event_key=event.get('event_key'))
    if subject_key.startswith('github:') and snapshot.get('commit_sha') and snapshot.get('documents'):
        from .repository_code_links import assess_repository_document,snapshot_document
        assess_repository_document(snapshot_document(snapshot),job['id'])
    return row['id']


def complete(job, cp):
    monitor_id = job['scope']['monitor_id']
    with store.connection() as conn:
        previous_cycle = conn.execute('SELECT last_success_at FROM monitor_subscriptions WHERE id=%s FOR UPDATE', (monitor_id,)).fetchone()
        conn.execute("UPDATE research_jobs SET status='completed',stage='done',last_success_at=now(),updated_at=now() WHERE id=%s", (job['id'],))
        conn.execute("UPDATE monitor_runs SET status='completed',pages=%s,metadata_seen=%s,coverage=%s,finished_at=now() WHERE id=%s",
                     (cp.get('pages', 0), cp.get('metadata_seen', 0), Jsonb(cp.get('coverage', {})), job['id']))
        conn.execute('''UPDATE monitor_subscriptions SET active_job_id=NULL,last_success_at=now(),last_error=NULL,
            coverage=%s,next_due_at=now()+(interval_seconds * interval '1 second'),updated_at=now() WHERE id=%s''',
                     (Jsonb(cp.get('coverage', {})), monitor_id))
        if job['scope'].get('source_id'):
            conn.execute("UPDATE source_registry SET states=states || %s,last_success_at=now(),last_failure=NULL WHERE id=%s",
                         (Jsonb({'metadata_searchable': True, 'continuous_updates': bool(previous_cycle and previous_cycle['last_success_at'])}), job['scope']['source_id']))


def connect_artifact(document, result, job):
    cid = job['scope'].get('candidate_id')
    if not cid:
        captured = save_page(job, {'candidates': [{'url': document['source_url'], 'kind': document['kind'],
                              'title': document['title'], 'metadata': document.get('metadata', {})}],
                              'coverage': {'boundary': 'direct or cached acquisition metadata'}})
        cid = captured[0]['candidate_id'] if captured else None
    if cid:
        store.one('UPDATE research_candidates SET artifact_id=%s,status=%s WHERE id=%s RETURNING id',
                  (result['artifact_id'], document['content_status'], cid))
    # Explicit links are candidates; they do not prove IP or official implementation.
    paper_key = document.get('artifact_key', '')
    if paper_key.startswith('arxiv:'):
        with store.connection() as conn:
            for link in document.get('links', []):
                from .acquisition import _repo_name
                repo = _repo_name(link.get('url', ''))
                if not repo:
                    continue
                proof = {'source_url': document['source_url'], 'version': document['version'],
                         'quote': link.get('text') or link['url'], 'locator': link.get('locator', {}),
                         'artifact_id': result['artifact_id'], 'version_id': result['version_id']}
                save_code_assessment(conn,paper_key,'github-name:'+repo.casefold(),'unverified_repository',
                                     ['paper_links_to_repository'],[proof],job['id'])
        from .repository_code_links import assess_paper_from_snapshots
        assess_paper_from_snapshots(document,job['id'])
    if document.get('kind') == 'repository':
        from .repository_code_links import assess_repository_document
        assess_repository_document(document,job['id'])


def save_code_assessment(conn,paper_key,repository_key,status,signals,evidence,job_id):
    prior = conn.execute('SELECT * FROM paper_code_links WHERE paper_key=%s AND repository_key=%s FOR UPDATE',
                         (paper_key,repository_key)).fetchone()
    if prior:
        conn.execute('''INSERT INTO paper_code_assessments(id,link_id,status,signals,evidence,assessment_hash,job_id)
            VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
            (store.identifier(),prior['id'],prior['status'],Jsonb(prior['signals']),Jsonb(prior['evidence']),
             digest([prior['status'],prior['signals'],prior['evidence']]),prior['job_id']))
        link_id = prior['id']
    else:
        link_id = store.identifier()
        conn.execute('INSERT INTO paper_code_links(id,paper_key,repository_key,status,signals,evidence,job_id) VALUES(%s,%s,%s,%s,%s,%s,%s)',
                     (link_id,paper_key,repository_key,status,Jsonb(signals),Jsonb(evidence),job_id))
    conn.execute('''INSERT INTO paper_code_assessments(id,link_id,status,signals,evidence,assessment_hash,job_id)
        VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
        (store.identifier(),link_id,status,Jsonb(signals),Jsonb(evidence),digest([status,signals,evidence]),job_id))
    preserve_verified=(prior and ((prior['status']=='official_implementation' and status!='official_implementation')
        or (status=='unverified_repository' and prior['status']!='unverified_repository')))
    if not preserve_verified:
        conn.execute('UPDATE paper_code_links SET status=%s,signals=%s,evidence=%s,job_id=%s WHERE id=%s',
                     (status,Jsonb(signals),Jsonb(evidence),job_id,link_id))
    return link_id
