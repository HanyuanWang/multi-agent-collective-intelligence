"""PostgreSQL persistence owned exclusively by this service."""
import hashlib
import json
import os
import re
import uuid
from contextlib import contextmanager
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[1]
EXTRACTOR = 'extractive-evidence-v1'


def identifier():
    return uuid.uuid4().hex


def timestamp():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def connection():
    dsn = os.getenv('RT_DATABASE_URL', '')
    if not dsn.startswith(('postgresql://', 'postgres://')):
        raise RuntimeError('RT_DATABASE_URL must configure an independent PostgreSQL database')
    schema = os.getenv('RT_TEST_SCHEMA', '')
    if schema and not re.fullmatch(r'rt_test_[a-f0-9]{32}', schema):
        raise RuntimeError('Invalid isolated test schema')
    options = {'options': '-c search_path=' + schema} if schema else {}
    with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=15,
                         application_name='research-technology:'+os.getenv('RT_WORKER_ROLE','api-cli')+(':synthetic' if schema else ''), **options) as conn:
        yield conn


def rows(query, args=()):
    with connection() as conn:
        return conn.execute(query, args).fetchall()


def one(query, args=()):
    with connection() as conn:
        return conn.execute(query, args).fetchone()


def migrate():
    with connection() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(18780001)')
        conn.execute('CREATE TABLE IF NOT EXISTS schema_migrations(version text PRIMARY KEY, applied_at timestamptz DEFAULT now())')
        for path in sorted((ROOT / 'migrations').glob('*.sql')):
            if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=%s', (path.name,)).fetchone():
                conn.execute(path.read_text('utf-8-sig'))
                conn.execute('INSERT INTO schema_migrations(version) VALUES(%s)', (path.name,))


def import_sources():
    from import_registry import build
    registry = build()
    with connection() as conn:
        for source in registry['sources']:
            states = source.pop('states')
            source['connector'] = 'official_html' if source['owner_agent'] == 'research-technology' else 'other_agent'
            conn.execute('''INSERT INTO source_registry(id,config,states) VALUES(%s,%s,%s)
                ON CONFLICT(id) DO UPDATE SET config=excluded.config, updated_at=now()''',
                (source['source_id'], Jsonb(source), Jsonb(states)))
    return registry['counts']


def sources():
    return [dict(row['config'], states=row['states'], last_success_at=row['last_success_at'],
                 last_failure=row['last_failure'], next_check_at=row['next_check_at'])
            for row in rows('SELECT * FROM source_registry ORDER BY config->>\'category\',config->>\'priority\',config->>\'name\'')]


def event(job_id, stage, status, message, details=None):
    one('INSERT INTO job_events(job_id,stage,status,message,details) VALUES(%s,%s,%s,%s,%s) RETURNING id',
        (job_id, stage, status, message, Jsonb(details or {})))


def checkpoint(job_id, stage, value, cursor=None):
    with connection() as conn:
        conn.execute('UPDATE research_jobs SET stage=%s,checkpoint=%s,cursor=COALESCE(%s,cursor),updated_at=now(),heartbeat=now() WHERE id=%s',
                     (stage, Jsonb(value), Jsonb(cursor) if cursor is not None else None, job_id))
        conn.execute('INSERT INTO job_checkpoints(job_id,stage,checkpoint) VALUES(%s,%s,%s)', (job_id, stage, Jsonb(value)))
        conn.execute("INSERT INTO worker_health(id,last_progress_at) VALUES('main',now()) ON CONFLICT(id) DO UPDATE SET last_progress_at=now()")


def create_job(mode, scope, budget, interval_seconds=None):
    job_id = identifier()
    row = one('''INSERT INTO research_jobs(id,mode,scope,budget,interval_seconds)
        VALUES(%s,%s,%s,%s,%s) RETURNING *''', (job_id, mode, Jsonb(scope), Jsonb(budget), interval_seconds))
    event(job_id, 'discovery', 'queued', '任务已持久化；尚未检索或形成研究结论')
    return row


def job(job_id):
    result = one('SELECT * FROM research_jobs WHERE id=%s', (job_id,))
    if result:
        result['events'] = rows('SELECT * FROM job_events WHERE job_id=%s ORDER BY id DESC LIMIT 100', (job_id,))[::-1]
    return result


def control(job_id, action):
    with connection() as conn:
        row = conn.execute('SELECT * FROM research_jobs WHERE id=%s FOR UPDATE', (job_id,)).fetchone()
        if not row:
            return None
        if action == 'resume' and row['status'] in ('paused', 'failed', 'dead_letter', 'retry_wait', 'scheduled'):
            conn.execute("UPDATE research_jobs SET status='queued',requested_action=NULL,error=NULL,retry_count=0,checkpoint=checkpoint-'candidate_retry',next_run_at=now(),updated_at=now() WHERE id=%s", (job_id,))
        elif action in ('pause', 'cancel') and row['status'] not in ('completed', 'cancelled'):
            if row['status'] == 'running':
                conn.execute('UPDATE research_jobs SET requested_action=%s WHERE id=%s', (action, job_id))
            else:
                conn.execute('UPDATE research_jobs SET status=%s,requested_action=NULL,updated_at=now() WHERE id=%s',
                             ('paused' if action == 'pause' else 'cancelled', job_id))
        else:
            raise ValueError('此状态不支持该操作')
    event(job_id, row['stage'], action, '用户操作：' + action)
    return job(job_id)


def check_source(source_id, job_id, status, details):
    if not source_id:
        return
    with connection() as conn:
        conn.execute('INSERT INTO source_checks(id,source_id,job_id,status,details) VALUES(%s,%s,%s,%s,%s)',
                     (identifier(), source_id, job_id, status, Jsonb(details)))
        if status == 'success':
            conn.execute("UPDATE source_registry SET last_success_at=now(),last_failure=NULL,states=states || %s WHERE id=%s",
                         (Jsonb({'entry_readable': True}), source_id))
        else:
            conn.execute('UPDATE source_registry SET last_failure=%s WHERE id=%s', (Jsonb(details), source_id))


def ingest(document, extracted, job_id, owned_connection=None):
    """Version, findings, quotes, relationships and event commit atomically."""
    artifact_id, version_id = identifier(), identifier()
    document = dict(document)
    extracted = dict(extracted)
    extractor_id = '|'.join((document.get('extractor_version', 'sections-unknown'),
                             extracted.get('extractor_version', EXTRACTOR)))
    extracted['findings'] = [f for f in extracted.get('findings', []) if f.get('quote', '').strip() and
                             any(f['quote'].strip() in s.get('text', '') for s in document.get('sections', []))]
    raw_hash = document.get('raw_sha256') or hashlib.sha256(json.dumps(document, sort_keys=True).encode()).hexdigest()
    version = str(document.get('version') or raw_hash[:16])
    with (connection() if owned_connection is None else nullcontext(owned_connection)) as conn:
        artifact = conn.execute('''INSERT INTO research_artifacts(id,artifact_key,kind,title,source_url,metadata,last_checked_at)
            VALUES(%s,%s,%s,%s,%s,%s,%s::timestamptz) ON CONFLICT(artifact_key) DO UPDATE
            SET last_checked_at=GREATEST(research_artifacts.last_checked_at,excluded.last_checked_at) RETURNING *''',
            (artifact_id, document['artifact_key'], document['kind'], document['title'], document['source_url'], Jsonb(document.get('metadata', {})),
             document.get('fetched_at') or timestamp())).fetchone()
        artifact_id = artifact['id']
        prior = conn.execute('SELECT * FROM artifact_versions WHERE artifact_id=%s AND version=%s AND raw_sha256=%s AND extractor_version=%s',
                             (artifact_id, version, raw_hash, extractor_id)).fetchone()
        if prior:
            return {'artifact_id': artifact_id, 'version_id': prior['id'], 'changed': False}
        conn.execute('INSERT INTO artifact_versions(id,artifact_id,version,raw_sha256,document,extraction,extractor_version) VALUES(%s,%s,%s,%s,%s,%s,%s)',
                     (version_id, artifact_id, version, raw_hash, Jsonb(document), Jsonb(extracted), extractor_id))
        evidence_ids = []
        for finding in extracted.get('findings', []):
            quote = finding.get('quote', '').strip()
            # A model or parser cannot create evidence not present in acquired text.
            if not quote or not any(quote in s.get('text', '') for s in document.get('sections', [])):
                continue
            evidence_id = identifier()
            locator = finding.get('locator', {})
            if not isinstance(locator, dict):
                locator = {'location': locator}
            conn.execute('''INSERT INTO evidence(id,artifact_id,version_id,source_url,quote,locator,claim_type,extractor_version)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s)''',
                (evidence_id, artifact_id, version_id, document['source_url'], quote, Jsonb(locator), finding.get('claim_type', 'author_reported'), extractor_id))
            conn.execute('INSERT INTO technical_findings(id,artifact_id,version_id,kind,statement,evidence_id) VALUES(%s,%s,%s,%s,%s,%s)',
                         (identifier(), artifact_id, version_id, finding['kind'], finding['statement'], evidence_id))
            evidence_ids.append(evidence_id)
        for experiment in extracted.get('experiments', []):
            # Only results carrying their own quote can enter a numeric result record.
            quote = experiment.get('quote', '')
            if quote and any(quote in s.get('text', '') for s in document.get('sections', [])):
                eid = identifier()
                conn.execute('INSERT INTO evidence(id,artifact_id,version_id,source_url,quote,locator,claim_type,extractor_version) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)',
                             (eid, artifact_id, version_id, document['source_url'], quote, Jsonb(experiment.get('evidence_locator', {})), experiment.get('result_origin', 'author_reported'), extractor_id))
                conn.execute('INSERT INTO experiment_results(id,artifact_id,version_id,data,evidence_id) VALUES(%s,%s,%s,%s,%s)',
                             (identifier(), artifact_id, version_id, Jsonb(experiment), eid))
        for relation in extracted.get('relations', []):
            target = relation.get('target') or relation.get('target_url', '')
            evidence_id = None
            link = next((link for link in document.get('links', []) if link.get('url') == target), None)
            if link:
                evidence_id = identifier()
                conn.execute('''INSERT INTO evidence(id,artifact_id,version_id,source_url,quote,locator,claim_type,verification_status,extractor_version)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                    (evidence_id, artifact_id, version_id, document['source_url'], link.get('text') or target,
                     Jsonb(dict(link.get('locator', {}), target_url=target)), 'explicit_link', 'raw_document_link', extractor_id))
            conn.execute('''INSERT INTO entity_relations(id,artifact_id,version_id,relation_type,target,status,details)
                VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                (identifier(), artifact_id, version_id, relation.get('relation_type', 'linked_asset'), target,
                 relation.get('status', 'pending_review'), Jsonb(relation)))
            if evidence_id:
                conn.execute('UPDATE entity_relations SET evidence_id=%s WHERE version_id=%s AND relation_type=%s AND target=%s',
                             (evidence_id, version_id, relation.get('relation_type', 'linked_asset'), target))
        previous = artifact['current_version']
        old = conn.execute('SELECT version,document FROM artifact_versions WHERE id=%s', (previous,)).fetchone() if previous else None
        old_number = re.search(r'v(\d+)$', old['version']) if old else None
        new_number = re.search(r'v(\d+)$', version)
        promote = not (old_number and new_number and int(new_number[1]) < int(old_number[1]))
        if old and old['version'] == version:
            old_characters = sum(len(s.get('text', '')) for s in old['document'].get('sections', []))
            new_characters = sum(len(s.get('text', '')) for s in document.get('sections', []))
            if old_characters > 0 and new_characters == 0:
                promote = False
        if promote:
            conn.execute('UPDATE research_artifacts SET title=%s,source_url=%s,current_version=%s,metadata=%s,updated_at=now() WHERE id=%s',
                         (document['title'], document['source_url'], version_id, Jsonb(document.get('metadata', {})), artifact_id))
        conn.execute('INSERT INTO change_events(id,artifact_id,version_id,kind,details) VALUES(%s,%s,%s,%s,%s)',
                     (identifier(), artifact_id, version_id, 'discovered' if not previous else 'version_changed',
                      Jsonb({'previous_version_id': previous, 'promoted_to_current': promote, 'job_id': job_id, 'evidence_ids': evidence_ids,
                             'change_note': '首次入库' if not previous else '原文版本或提取器发生变化；保留旧版证据，尚未进行语义差异核验'})))
        conn.execute("INSERT INTO worker_health(id,last_ingested_at,last_progress_at) VALUES('main',now(),now()) ON CONFLICT(id) DO UPDATE SET last_ingested_at=now(),last_progress_at=now()")
    return {'artifact_id': artifact_id, 'version_id': version_id, 'changed': True, 'evidence_ids': evidence_ids}


def artifacts(query=''):
    found = rows('''SELECT a.*,v.version,v.document->>'content_status' AS content_status,
                    v.extraction->>'analysis_status' AS analysis_status,
                    v.extraction->'findings' AS findings,v.document->'gaps' AS gaps,
                    v.document->'coverage' AS coverage
                FROM research_artifacts a LEFT JOIN artifact_versions v ON v.id=a.current_version
                WHERE a.title ILIKE %s OR a.metadata::text ILIKE %s ORDER BY a.updated_at DESC LIMIT 200''',
                 ('%' + query + '%', '%' + query + '%'))
    return found


def artifact(artifact_id):
    result = one('SELECT * FROM research_artifacts WHERE id=%s', (artifact_id,))
    if not result:
        return None
    versions = rows('SELECT id,version,raw_sha256,extractor_version,fetched_at FROM artifact_versions WHERE artifact_id=%s ORDER BY fetched_at DESC', (artifact_id,))
    version = one('SELECT * FROM artifact_versions WHERE id=%s', (result['current_version'],))
    result.update({k: v for k, v in version['document'].items() if k not in ('raw_bytes',)})
    result['id'] = artifact_id
    result['versions'] = versions
    result['findings'] = rows('''SELECT f.*,e.quote,e.locator,e.claim_type,e.verification_status FROM technical_findings f
        JOIN evidence e ON f.evidence_id=e.id WHERE f.version_id=%s''', (version['id'],))
    result['experiments'] = rows('SELECT * FROM experiment_results WHERE version_id=%s', (version['id'],))
    result['relations'] = rows('SELECT * FROM entity_relations WHERE version_id=%s', (version['id'],))
    result['analysis_status'] = version['extraction'].get('analysis_status', 'pending')
    result['gaps'] = list(dict.fromkeys(str(g) for g in result.get('gaps', []) + version['extraction'].get('gaps', [])))
    result['data_as_of'] = version['document'].get('fetched_at') or version['fetched_at']
    result['parsed_at'] = version['fetched_at']
    result['latest_successful_check_at'] = result['last_checked_at']
    return result
