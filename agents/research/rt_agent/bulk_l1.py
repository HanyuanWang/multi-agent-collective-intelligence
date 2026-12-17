"""Verified snapshot metadata -> L1 using COPY and bounded set operations.

Only immutable gzip JSONL paths enter the queue.  Rows, observations, the
downstream taxonomy task and cursor commit together.  No author entities,
fulltext jobs, model calls or DOI alias rewrites occur in this path.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import time
from datetime import date, datetime, timezone
from pathlib import Path
from .storage_paths import stored_path, bulk_root

from psycopg.types.json import Jsonb

from . import history, monitor_store as ms, store, taxonomy
from .snapshot_proof import complete_receipt as _complete_receipt, validated_snapshot_receipt

SOURCE = 'arxiv_official_kaggle_snapshot'
RULE = 'bulk-l1-category-membership-v1'
FORMAT = 'jsonl-gzip-v1'
DEFAULT_ROOT = bulk_root()
STRONG_DATES = ('verified_v1_history', 'verified_submission_history',
                'verified_snapshot_v1_history', 'date_conflict_needs_review')


def _sha(value):
    return isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value) is not None


def _datetime(value):
    if not value:
        return None
    try:
        result = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return result if result.tzinfo else result.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _day(value):
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except (TypeError, ValueError):
        return None


def _asset(conn, payload):
    """A JSON 'verified' flag is never an integrity receipt."""
    sid = payload.get('snapshot_id') or payload.get('snapshot_asset_id')
    asset = conn.execute('SELECT * FROM bulk_snapshot_assets WHERE id=%s FOR SHARE', (sid,)).fetchone()
    if not asset:
        raise ValueError('Bulk snapshot asset is not registered')
    if not _complete_receipt(asset) or asset['archive_sha256'] != payload.get('archive_sha256'):
        raise ValueError('Bulk snapshot lacks a complete verified archive integrity receipt')
    return asset


def read_candidates(payload):
    """Verify compressed AND JSONL bytes on one file handle before any write."""
    root = stored_path(os.environ.get('RT_BULK_DIR') or os.environ.get('RT_BULK_SNAPSHOT_DIR') or DEFAULT_ROOT).resolve()
    path = stored_path(payload['candidate_path']).resolve(strict=True)
    if path == root or not path.is_relative_to(root) or not path.is_file():
        raise ValueError('Bulk candidate path escapes the trusted bulk directory')
    if payload.get('candidate_format') != FORMAT or not _sha(payload.get('candidate_sha256')):
        raise ValueError('Unsupported or unhashed bulk candidate file')
    if not _sha(payload.get('candidate_content_sha256')):
        raise ValueError('Bulk JSONL content digest is missing')
    with path.open('rb') as raw:
        before = os.fstat(raw.fileno())
        digest = hashlib.sha256()
        for block in iter(lambda: raw.read(1024 * 1024), b''):
            digest.update(block)
        if digest.hexdigest() != payload['candidate_sha256']:
            raise ValueError('Bulk compressed candidate digest mismatch')
        raw.seek(0)
        content = hashlib.sha256()
        candidates = []
        with gzip.GzipFile(fileobj=raw, mode='rb') as stream:
            for line in stream:
                content.update(line)
                candidate = json.loads(line)
                if not isinstance(candidate, dict):
                    raise ValueError('Each bulk JSONL record must be an object')
                candidates.append(candidate)
        after = os.fstat(raw.fileno())
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError('Bulk candidate file changed while it was being verified')
    if content.hexdigest() != payload['candidate_content_sha256']:
        raise ValueError('Bulk candidate JSONL content digest mismatch')
    if len(candidates) != int(payload['candidate_count']):
        raise ValueError('Bulk candidate count does not match the immutable chunk')
    return candidates


def _prepared(candidate, asset, ordinal):
    meta = candidate.get('metadata')
    if not isinstance(meta, dict) or candidate.get('kind') != 'paper':
        raise ValueError('Bulk L1 requires paper metadata objects')
    key, version = ms.identity(candidate)
    if not key.startswith('arxiv:') or (candidate.get('candidate_key') and candidate['candidate_key'] != key):
        raise ValueError('Bulk candidate must carry an unambiguous arXiv identifier')
    if not validated_snapshot_receipt(meta, asset):
        raise ValueError('Bulk candidate source provenance or locator does not match its verified asset')
    locator = meta.get('metadata_locator') or {}
    versions = meta.get('version_history') or []
    if not isinstance(versions, list):
        raise ValueError('Bulk version_history must be a list')
    v1 = next((item for item in versions if isinstance(item, dict) and item.get('version') == 'v1'
               and _day(item.get('date'))), None)
    numbered = [int(item['version'][1:]) for item in versions if isinstance(item, dict)
                and re.fullmatch('v[1-9][0-9]*', str(item.get('version', '')))]
    number = max(numbered, default=0)
    explicit = re.fullmatch('v([1-9][0-9]*)', version)
    if explicit and number and int(explicit[1]) != number:
        raise ValueError('Bulk latest version disagrees with its explicit version history')
    if number:
        version = 'v' + str(number)
    first = _day(v1['date']) if v1 else None
    latest = max((_datetime(item.get('date')) for item in versions if isinstance(item, dict)
                  and _datetime(item.get('date'))), default=None)
    categories = meta.get('categories') or []
    if isinstance(categories, str):
        categories = categories.split()
    relevance = 'core_in_scope' if set(categories) & set(history.CORE) else 'undetermined'
    evidence = {'source_url': meta['source_url'], 'metadata_source': SOURCE,
                'snapshot_asset_id': asset['id'], 'archive_sha256': asset['archive_sha256'],
                'member': asset['member_name'], 'locator': locator, 'version': v1,
                'basis': 'explicit_v1_version_history' if first else 'snapshot_has_no_valid_v1_history',
                'archive_integrity_verified_at': asset['verified_at'].isoformat()}
    return (ordinal, key, candidate.get('title') or key, candidate['url'], version, number,
            ms.digest(meta), Jsonb(meta), first, latest, Jsonb(evidence), relevance,
            store.identifier(), store.identifier())


def _copy(conn, batch, asset):
    conn.execute('''CREATE TEMP TABLE bulk_l1_stage (
      ordinal integer, candidate_key text PRIMARY KEY,title text,url text,version_label text,version_no integer,
      metadata_hash text,metadata jsonb,first_submitted_at date,latest_version_at timestamptz,
      evidence jsonb,relevance text,candidate_id text,version_id text) ON COMMIT DROP''')
    with conn.cursor().copy('COPY bulk_l1_stage FROM STDIN') as copying:
        for index, candidate in enumerate(batch):
            copying.write_row(_prepared(candidate, asset, index))


def _write_l1(conn, asset, job_id):
    # Every matching record enters L1 before any taxonomy/priority work.  COPY
    # and set operations avoid per-author writes and per-paper SQL round trips.
    # A new row can carry its already allocated version pointer immediately:
    # its source version is inserted below in this same atomic transaction.
    # Avoid updating identical title/metadata again, which rebuilds the large
    # metadata FTS/trigram indexes and duplicates TOAST work on every new paper.
    # ON CONFLICT deliberately leaves an existing canonical pointer untouched.
    conn.execute('''INSERT INTO research_candidates(id,candidate_key,kind,canonical_url,title,metadata,last_seen_at,current_metadata_version)
      SELECT candidate_id,candidate_key,'paper',url,title,metadata,%s,version_id FROM bulk_l1_stage ORDER BY candidate_key
      ON CONFLICT(candidate_key) DO UPDATE SET last_seen_at=excluded.last_seen_at
      WHERE research_candidates.last_seen_at<excluded.last_seen_at''', (asset['verified_at'],))
    conn.execute('''UPDATE bulk_l1_stage s SET candidate_id=c.id
      FROM research_candidates c WHERE c.candidate_key=s.candidate_key''')
    conn.execute('''INSERT INTO candidate_versions(id,candidate_id,version_label,metadata_hash,metadata,source_url,disclosed_at)
      SELECT version_id,candidate_id,version_label,metadata_hash,metadata,url,latest_version_at::text
      FROM bulk_l1_stage ORDER BY candidate_key
      ON CONFLICT(candidate_id,version_label,metadata_hash) DO NOTHING''')
    conn.execute('''UPDATE bulk_l1_stage s SET version_id=v.id FROM candidate_versions v
      WHERE v.candidate_id=s.candidate_id AND v.version_label=s.version_label AND v.metadata_hash=s.metadata_hash''')
    conn.execute('''INSERT INTO candidate_observations(id,candidate_id,version_id,job_id,source_url,provenance)
      SELECT md5(s.candidate_id||s.version_id||%s),s.candidate_id,s.version_id,%s,%s,
        jsonb_build_object('metadata_only',true,'content_layer','L1','source',s.evidence,
          'quote',s.title,'locator',s.metadata->'metadata_locator',
          'claim_boundary','Source-reported snapshot metadata; no fulltext or authorship identity inference')
      FROM bulk_l1_stage s ON CONFLICT DO NOTHING''',
                 (job_id, job_id, asset['source_manifest']['source_url']))
    # Equal-version official Raw/abs data remain canonical.  A newer Raw vN
    # also keeps its pointer.  Every snapshot source version still exists above.
    conn.execute('''UPDATE research_candidates c SET current_metadata_version=s.version_id,
      title=s.title,metadata=(c.metadata-'oai_metadata_prefix'-'raw_sha256'-'raw_path'-'oai_response_date')||s.metadata
      FROM bulk_l1_stage s LEFT JOIN research_candidates old ON old.id=s.candidate_id
      LEFT JOIN candidate_versions v ON v.id=old.current_metadata_version
      WHERE c.id=s.candidate_id AND c.current_metadata_version IS DISTINCT FROM s.version_id
        AND (v.id IS NULL OR s.version_no>COALESCE(NULLIF(substring(v.version_label from '^v([0-9]+)$'),'')::integer,0)
          OR (s.version_no=COALESCE(NULLIF(substring(v.version_label from '^v([0-9]+)$'),'')::integer,0)
            AND COALESCE(v.metadata->>'oai_metadata_prefix','')<>'arXivRaw'
            AND COALESCE(v.metadata->>'metadata_source','')<>'arxiv_official_abs_history'))''')
    conn.execute('''INSERT INTO paper_index_state(candidate_id,first_submitted_at,latest_version_at,target_membership,
      relevance,normalization_status,policy_version,priority_score,index_date,date_basis,date_precision,
      last_source_check_at,submission_date_status,submission_date_evidence,date_lower_bound,date_upper_bound)
      SELECT s.candidate_id,s.first_submitted_at,s.latest_version_at,
        CASE WHEN s.first_submitted_at BETWEEN %s::date AND %s::date THEN 'in_target'
             WHEN s.first_submitted_at IS NULL THEN 'unknown_date' ELSE 'out_of_target' END,
        s.relevance,'normalized',%s,CASE WHEN s.relevance='core_in_scope' THEN 30 ELSE 0 END,
        s.first_submitted_at,CASE WHEN s.first_submitted_at IS NOT NULL THEN 'arxiv_first_submission' ELSE 'unknown_or_coarse' END,
        CASE WHEN s.first_submitted_at IS NOT NULL THEN 'day' END,%s,
        CASE WHEN s.first_submitted_at IS NOT NULL THEN 'verified_snapshot_v1_history' ELSE 'unknown_date' END,
        s.evidence,s.first_submitted_at,s.first_submitted_at
      FROM bulk_l1_stage s ORDER BY s.candidate_id
      ON CONFLICT(candidate_id) DO UPDATE SET
        first_submitted_at=CASE WHEN paper_index_state.submission_date_status=ANY(%s)
          OR excluded.first_submitted_at IS NULL THEN paper_index_state.first_submitted_at ELSE excluded.first_submitted_at END,
        latest_version_at=GREATEST(paper_index_state.latest_version_at,excluded.latest_version_at),
        submission_date_status=CASE
          WHEN paper_index_state.submission_date_status='date_conflict_needs_review' THEN 'date_conflict_needs_review'
          WHEN paper_index_state.submission_date_status=ANY(%s) AND excluded.first_submitted_at IS NOT NULL
            AND paper_index_state.first_submitted_at IS NOT NULL AND paper_index_state.first_submitted_at<>excluded.first_submitted_at
            THEN 'date_conflict_needs_review'
          WHEN paper_index_state.submission_date_status=ANY(%s) OR excluded.first_submitted_at IS NULL
            THEN paper_index_state.submission_date_status ELSE excluded.submission_date_status END,
        submission_date_evidence=CASE
          WHEN paper_index_state.submission_date_status='date_conflict_needs_review' THEN paper_index_state.submission_date_evidence
          WHEN paper_index_state.submission_date_status=ANY(%s) AND excluded.first_submitted_at IS NOT NULL
            AND paper_index_state.first_submitted_at IS NOT NULL AND paper_index_state.first_submitted_at<>excluded.first_submitted_at
            THEN jsonb_build_object('prior',paper_index_state.submission_date_evidence,'incoming',excluded.submission_date_evidence,
              'incoming_date',excluded.first_submitted_at,'prior_date',paper_index_state.first_submitted_at)
          WHEN paper_index_state.submission_date_status=ANY(%s) OR excluded.first_submitted_at IS NULL
            THEN paper_index_state.submission_date_evidence ELSE excluded.submission_date_evidence END,
        relevance=CASE WHEN paper_index_state.relevance IN ('core_in_scope','matched_ai')
          THEN paper_index_state.relevance ELSE excluded.relevance END,
        last_source_check_at=GREATEST(paper_index_state.last_source_check_at,excluded.last_source_check_at),
        normalization_status='normalized',last_synced_at=now(),normalized_at=now()''',
                 (history.START, history.END, RULE, asset['verified_at'], *([list(STRONG_DATES)] * 5)))
    # Date-derived columns must follow the resolved date, including conflicts.
    conn.execute('''UPDATE paper_index_state p SET index_date=p.first_submitted_at,
      date_basis=CASE WHEN p.first_submitted_at IS NULL THEN 'unknown_or_coarse' ELSE 'arxiv_first_submission' END,
      date_precision=CASE WHEN p.first_submitted_at IS NOT NULL THEN 'day' END,
      date_lower_bound=p.first_submitted_at,date_upper_bound=p.first_submitted_at,
      target_membership=CASE WHEN p.first_submitted_at BETWEEN %s::date AND %s::date THEN 'in_target'
        WHEN p.first_submitted_at IS NULL THEN 'unknown_date' ELSE 'out_of_target' END
      FROM bulk_l1_stage s WHERE p.candidate_id=s.candidate_id''', (history.START, history.END))


def _finish_task(conn, task_id, cursor, state, details, stage='bulk_l1_committed'):
    conn.execute('''UPDATE pipeline_queue SET cursor=%s,state=%s,error=NULL,claimed_by=NULL,heartbeat=now(),
      next_run_at=now(),completed_at=CASE WHEN %s='completed' THEN now() ELSE NULL END WHERE id=%s''',
                 (Jsonb(cursor), state, state, task_id))
    conn.execute('''INSERT INTO pipeline_events(task_id,role,stage,state,details)
      VALUES(%s,'normalization',%s,%s,%s)''', (task_id, stage, state, Jsonb(details)))


def process(task):
    started = time.monotonic()
    with store.connection() as conn:
        live = conn.execute('SELECT * FROM pipeline_queue WHERE id=%s FOR UPDATE', (task['id'],)).fetchone()
        if not live:
            raise ValueError('Bulk normalization task is not persisted')
        if live['state'] == 'completed':
            return dict(live['cursor'], already_completed=True)
        payload = live['payload']
        asset = _asset(conn, payload)
        candidates = read_candidates(payload)
        cursor = dict(live['cursor'])
        offset = int(cursor.get('offset', 0))
        if not 0 <= offset <= len(candidates):
            raise ValueError('Bulk normalization cursor is outside the immutable chunk')
        size = max(1, min(int(os.environ.get('RT_BULK_L1_BATCH_SIZE', '1000')), 5000))
        batch = candidates[offset:offset + size]
        if batch:
            _copy(conn, batch, asset)
            _write_l1(conn, asset, payload['job_id'])
        offset += len(batch)
        cursor.update(offset=offset, candidate_count=len(candidates), archive_sha256=asset['archive_sha256'])
        complete = offset == len(candidates)
        if complete and candidates:
            history.enqueue(conn, 'normalization', 'bulk_taxonomy_page', 'bulk-taxonomy:' + live['id'],
                            dict(payload, priority='bulk_taxonomy_deferred'))
        details = dict(cursor, batch_count=len(batch), elapsed_seconds=round(time.monotonic() - started, 3),
                       all_candidates_kept_before_priority=True, author_entities_expanded=False,
                       fulltext_queued=False, snapshot_asset_id=asset['id'])
        _finish_task(conn, live['id'], cursor, 'completed' if complete else 'queued', details)
    return details


def process_taxonomy(task):
    """Optional title/abstract labels run after durable L1; never fan out authors."""
    from .normalization import priority
    with store.connection() as conn:
        live = conn.execute('SELECT * FROM pipeline_queue WHERE id=%s FOR UPDATE', (task['id'],)).fetchone()
        if not live:
            raise ValueError('Bulk taxonomy task is not persisted')
        if live['state'] == 'completed':
            return dict(live['cursor'], already_completed=True)
        payload = live['payload']
        asset = _asset(conn, payload)
        candidates = read_candidates(payload)
        cursor = dict(live['cursor'])
        offset = int(cursor.get('offset', 0))
        if not 0 <= offset <= len(candidates):
            raise ValueError('Bulk taxonomy cursor is outside the immutable chunk')
        batch = candidates[offset:offset + 100]
        if batch:
            _copy(conn, batch, asset)
            conn.execute('''UPDATE bulk_l1_stage s SET candidate_id=c.id,version_id=v.id
              FROM research_candidates c JOIN candidate_versions v ON v.candidate_id=c.id
              WHERE c.candidate_key=s.candidate_key AND v.version_label=s.version_label AND v.metadata_hash=s.metadata_hash''')
            rows = {row['candidate_key']: row for row in conn.execute('SELECT * FROM bulk_l1_stage').fetchall()}
            # Every normalization writer takes index locks in candidate_id
            # order. Source/file order differs because candidate IDs are UUIDs.
            for candidate in sorted(batch, key=lambda item: rows[ms.identity(item)[0]]['candidate_id']):
                key, _ = ms.identity(candidate)
                row = rows[key]
                if not conn.execute('SELECT 1 FROM candidate_versions WHERE id=%s', (row['version_id'],)).fetchone():
                    raise ValueError('Taxonomy requires the committed L1 source version')
                classified = taxonomy.classify(candidate)
                for label in classified['labels']:
                    conn.execute('''INSERT INTO paper_topics(candidate_id,version_id,topic_id,topic_path,label,basis,status,rule_version)
                      VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                                 (row['candidate_id'], row['version_id'], label['id'], Jsonb(label['path']),
                                  label['label'], Jsonb(label['basis']), label['status'], classified['rule_version']))
                # Older snapshot taxonomy must not reduce current metadata priority.
                conn.execute('''UPDATE paper_index_state SET
                  relevance=CASE WHEN relevance='core_in_scope' OR (relevance='matched_ai' AND %s='undetermined')
                    THEN relevance ELSE %s END,
                  priority_score=GREATEST(priority_score,%s),policy_version=%s
                  WHERE candidate_id=%s''',
                             (classified['relevance'], classified['relevance'], priority(classified), classified['rule_version'], row['candidate_id']))
        offset += len(batch)
        cursor.update(offset=offset, candidate_count=len(candidates))
        _finish_task(conn, live['id'], cursor, 'completed' if offset == len(candidates) else 'queued',
                     dict(cursor, taxonomy_only=True, author_entities_expanded=False, fulltext_queued=False),
                     stage='bulk_taxonomy_committed')
    return cursor
