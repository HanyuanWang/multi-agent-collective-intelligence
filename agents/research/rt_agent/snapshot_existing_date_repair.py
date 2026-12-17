"""Durable cached-ZIP date repair for a frozen set of existing weak papers.

This is not a second corpus selector. It never writes the original scan or
selected-ID ledgers and never infers dates from an identifier or update_date.
"""
from __future__ import annotations
import atexit
import hashlib
import json
import os
from pathlib import Path
from .storage_paths import stored_path
import re
import tempfile
import threading
import time

from psycopg.types.json import Jsonb
from . import acquisition, bulk_snapshot_scan as scanner, history, paper_dedup, store
from .snapshot_proof import complete_receipt

KIND = 'snapshot_existing_date_repair'
VERSION = 'existing-weak-date-snapshot-repair-1'
VERIFIED = ('verified_v1_history', 'verified_submission_history', 'verified_snapshot_v1_history',
            'verified_official_publication', 'verified_official_publication_interval')
ACTIVE = ('queued', 'running', 'retry_wait', 'budget_wait', 'waiting_children')
BATCH_LINES = 200000
MAX_BATCH_LINES = 500000
MAX_MATCHES = 1000
MAX_MATCHED_RAW_BYTES = 32 * 1024 * 1024
_READERS = {}
_LOCK = threading.Lock()
_ID_PREFIX = re.compile(rb'^\s*\{\s*"id"\s*:\s*"([^"\\]+)"')


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=str).encode('utf-8')


def _immutable(path, raw):
    path = scanner._approved(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if _sha(path.read_bytes()) != _sha(raw):
            raise ValueError('Existing immutable repair evidence differs; preserved')
        return str(path)
    descriptor, temporary = tempfile.mkstemp(prefix=path.name + '.', suffix='.partial', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as output:
            output.write(raw); output.flush(); os.fsync(output.fileno())
        os.link(temporary, path)
    except FileExistsError:
        if _sha(path.read_bytes()) != _sha(raw):
            raise ValueError('Concurrent immutable repair evidence differs')
    finally:
        # Only the unique temporary file created above is removed; old user
        # evidence and complete content-addressed hard links are retained.
        Path(temporary).unlink(missing_ok=True)
    return str(path)


def _target_rows(conn, start, end):
    return conn.execute('''WITH dated AS (
      SELECT c.id AS candidate_id,c.candidate_key,c.current_metadata_version,
        s.submission_date_status,s.first_submitted_at,s.index_date,s.date_lower_bound,s.date_upper_bound,
        s.target_membership,s.candidate_id AS normalized_id,to_jsonb(s) AS original_index_state,
        CASE WHEN s.candidate_id IS NOT NULL THEN COALESCE(s.index_date,s.first_submitted_at)
          WHEN pg_input_is_valid(substring(COALESCE(c.metadata->>'first_submitted_at',c.metadata->>'first_submission_date') FROM 1 FOR 10),'date')
          THEN substring(COALESCE(c.metadata->>'first_submitted_at',c.metadata->>'first_submission_date') FROM 1 FOR 10)::date END AS effective_date
      FROM research_candidates c LEFT JOIN paper_index_state s ON s.candidate_id=c.id
      WHERE c.kind='paper' AND c.candidate_key LIKE 'arxiv:%%'
        AND COALESCE(s.submission_date_status,'unknown_date')<>ALL(%s)
        AND COALESCE(s.submission_date_status,'')<>'date_conflict_needs_review'
        AND NOT EXISTS(SELECT 1 FROM candidate_aliases a WHERE a.alias_candidate_id=c.id AND a.status='resolved')
        AND NOT EXISTS(SELECT 1 FROM paper_work_aliases a WHERE a.alias_candidate_id=c.id AND a.status='resolved')
    ) SELECT * FROM dated WHERE (normalized_id IS NULL OR target_membership='in_target')
      AND COALESCE(daterange(COALESCE(date_lower_bound,effective_date),COALESCE(date_upper_bound,effective_date),'[]')
        <@ daterange(%s::date,%s::date,'[]'),false) ORDER BY candidate_key''',
        (list(VERIFIED), start, end)).fetchall()


def seed(snapshot_id, campaign_id=None, apply=False):
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ' + ('' if apply else ' READ ONLY'))
        asset = conn.execute('SELECT * FROM bulk_snapshot_assets WHERE id=%s', (snapshot_id,)).fetchone()
        if not asset or not complete_receipt(asset):
            raise ValueError('A complete verified official archive receipt is required')
        if campaign_id is None:
            campaigns = conn.execute("SELECT * FROM historical_campaigns WHERE config->>'bulk_bootstrap_asset'=%s", (snapshot_id,)).fetchall()
            if len(campaigns) != 1:
                raise ValueError('Exactly one existing campaign is required; specify campaign_id')
            campaign = campaigns[0]
        else:
            campaign = conn.execute('SELECT * FROM historical_campaigns WHERE id=%s', (campaign_id,)).fetchone()
        if not campaign or campaign['config'].get('bulk_bootstrap_asset') != snapshot_id:
            raise ValueError('Existing campaign must explicitly select this snapshot')
        targets = _target_rows(conn, str(campaign['target_start']), str(campaign['target_end']))
        for row in targets:
            if paper_dedup.normalize_arxiv(row['candidate_key']) != row['candidate_key'][6:]:
                raise ValueError('An existing weak record has a noncanonical arXiv identity')
        manifest = {'format': VERSION, 'snapshot_id': snapshot_id, 'archive_sha256': asset['archive_sha256'],
            'campaign_id': campaign['id'], 'target_start': str(campaign['target_start']),
            'target_end': str(campaign['target_end']), 'targets': targets,
            'original_selected_ledger_count': conn.execute('SELECT count(*) AS n FROM bulk_snapshot_record_ids WHERE snapshot_id=%s', (snapshot_id,)).fetchone()['n'],
            'selection_policy': 'Only existing weak in-target canonical arXiv papers; no identifier-month date inference; source v1 may correctly move a paper outside target.'}
        raw = _bytes(manifest); digest = _sha(raw)
        directory = scanner._approved(stored_path(asset['archive_path']).parent / 'existing-date-repair')
        path = directory / 'manifests' / (digest + '.json')
        job_id = _sha(('existing-date-repair-job:' + digest).encode())[:32]
        payload = {'snapshot_id': snapshot_id, 'archive_sha256': asset['archive_sha256'],
            'manifest_path': str(path), 'manifest_sha256': digest, 'job_id': job_id,
            'campaign_id': campaign['id'], 'priority': 'bulk_bootstrap', 'batch_lines': BATCH_LINES}
        result = {'checked_at': store.timestamp(), 'apply': apply, 'target_count': len(targets),
            'manifest': manifest, 'manifest_path': str(path), 'manifest_sha256': digest, 'payload': payload,
            'production_database_mutations': 0, 'network_requests': 0}
        if apply and targets:
            _immutable(path, raw)
            result['task_id'] = history.enqueue(conn, 'historical', KIND, 'existing-date-repair:' + digest, payload)
            result['production_database_mutations'] = 'one_idempotent_durable_task_only'
        return result


def _manifest(payload, asset):
    path = scanner._approved(payload['manifest_path'])
    raw = path.read_bytes()
    if _sha(raw) != payload.get('manifest_sha256'):
        raise ValueError('Frozen target-ID manifest SHA256 mismatch')
    manifest = json.loads(raw)
    if (manifest.get('format') != VERSION or manifest.get('snapshot_id') != asset['id']
        or manifest.get('archive_sha256') != asset['archive_sha256']
        or payload.get('archive_sha256') != asset['archive_sha256']
        or manifest.get('campaign_id') != payload.get('campaign_id')):
        raise ValueError('Frozen repair scope does not match its official asset/campaign')
    keys = [row['candidate_key'] for row in manifest['targets']]
    if not keys or len(keys) != len(set(keys)) or any(paper_dedup.normalize_arxiv(key) != key[6:] for key in keys):
        raise ValueError('Frozen repair scope must contain unique existing canonical arXiv IDs')
    return manifest


class _Reader:
    def __init__(self, asset, cursor):
        self.path, self.stat, self.archive, self.info = scanner._verify_asset(asset)
        self.stream = self.archive.open(self.info, 'r')
        self.offset = int(cursor.get('member_byte_offset', 0)); self.line_number = int(cursor.get('line_number', 0))
        if not 0 <= self.offset <= self.info.file_size or self.line_number < 0:
            self.close(); raise ValueError('Repair checkpoint is outside the verified ZIP member')
        if self.offset:
            previous = cursor.get('last_record') or {}
            start = previous.get('member_byte_offset'); length = previous.get('raw_record_bytes')
            if not isinstance(start, int) or not isinstance(length, int) or start + length != self.offset:
                self.close(); raise ValueError('Repair checkpoint lacks an exact prior-line receipt')
            self.stream.seek(start); raw = self.stream.read(length)
            if _sha(raw) != previous.get('raw_record_sha256') or not raw.endswith(b'\n'):
                self.close(); raise ValueError('Repair resume boundary does not match its source line')
        else:
            self.stream.seek(0)
        self.archive_sha256 = asset['archive_sha256']; self.lock = threading.Lock()

    def check(self):
        stat = self.path.stat()
        if (stat.st_size, stat.st_mtime_ns) != (self.stat.st_size, self.stat.st_mtime_ns):
            raise ValueError('Verified archive changed while repair was scanning')

    def close(self):
        for obj in (getattr(self, 'stream', None), getattr(self, 'archive', None)):
            if obj is not None:
                try: obj.close()
                except Exception: pass


def close_reader(task_id):
    with _LOCK:
        reader = _READERS.pop(task_id, None)
    if reader: reader.close()


def close_all():
    for task_id in tuple(_READERS): close_reader(task_id)


atexit.register(close_all)


def _reader(task_id, asset, cursor):
    with _LOCK:
        value = _READERS.get(task_id)
        if value and (value.offset != int(cursor.get('member_byte_offset', 0))
            or value.line_number != int(cursor.get('line_number', 0)) or value.archive_sha256 != asset['archive_sha256']):
            value.close(); value = None
        if value is None:
            value = _Reader(asset, cursor); _READERS[task_id] = value
        return value


def _batch(reader, asset, manifest, limit, max_matches=MAX_MATCHES, max_matched_bytes=MAX_MATCHED_RAW_BYTES):
    if min(limit, max_matches, max_matched_bytes) < 1:
        raise ValueError('Repair source, match and byte budgets must be positive')
    wanted = {row['candidate_key'][6:] for row in manifest['targets']}
    selected, errors, found = [], [], set()
    lines = 0; last = None; matched_raw_bytes = 0; stop_reason = 'line_limit'
    raw_dir = stored_path(asset['archive_path']).parent / 'existing-date-repair' / 'raw-records'
    while lines < limit and reader.offset < reader.info.file_size:
        start = reader.offset; previous_last = last
        raw = reader.stream.readline(scanner.MAX_LINE_BYTES + 1)
        if not raw: raise ValueError('ZIP member ended before its verified size')
        digest = hashlib.sha256(raw); length = len(raw); oversized = length > scanner.MAX_LINE_BYTES
        while oversized and not raw.endswith(b'\n') and reader.stream.tell() < reader.info.file_size:
            tail = reader.stream.readline(scanner.MAX_LINE_BYTES + 1); digest.update(tail); length += len(tail)
            if not tail or tail.endswith(b'\n'): break
        reader.offset = reader.stream.tell(); reader.line_number += 1; lines += 1
        last = {'member_byte_offset': start, 'raw_record_bytes': length, 'raw_record_sha256': digest.hexdigest()}
        prefix = _ID_PREFIX.match(raw)
        hint = prefix[1].decode('utf-8', errors='strict') if prefix else None
        if hint is not None and paper_dedup.normalize_arxiv(hint) not in wanted:
            continue
        try:
            if oversized: raise ValueError('Source record exceeds bounded JSON parse size')
            record = json.loads(raw.decode('utf-8-sig' if start == 0 else 'utf-8'))
            identifier = paper_dedup.normalize_arxiv(record.get('id'))
            if identifier not in wanted: continue
            if length > max_matched_bytes:
                raise acquisition.AcquisitionError('One matching source record exceeds the configured byte budget', code='repair_record_byte_budget')
            if matched_raw_bytes + length > max_matched_bytes:
                # This whole source line belongs to the NEXT dispatch. No raw
                # file, candidate, found-ID or locator has been published yet.
                reader.stream.seek(start); reader.offset = start; reader.line_number -= 1
                lines -= 1; last = previous_last; stop_reason = 'matched_raw_byte_limit'; break
            candidate = scanner.convert_record(record, asset, reader.line_number, start, digest.hexdigest(), length)
            if candidate['candidate_key'] != 'arxiv:' + identifier:
                raise ValueError('Converted source record changed its exact arXiv identity')
            candidate['metadata']['snapshot_raw_record_path'] = _immutable(raw_dir / (digest.hexdigest() + '.json'), raw)
            selected.append(candidate); found.add(identifier); matched_raw_bytes += length
            if len(selected) >= max_matches:
                stop_reason = 'matching_record_limit'; break
            if matched_raw_bytes >= max_matched_bytes:
                stop_reason = 'matched_raw_byte_limit'; break
        except (ValueError, TypeError, KeyError, UnicodeDecodeError) as exc:
            errors.append({'message': str(exc)[:500], 'source_id_hint': hint,
                'line_number': reader.line_number, **last})
    return {'candidates': selected, 'found_ids': sorted(found), 'errors': errors,
        'lines': lines, 'last_record': last, 'eof': reader.offset == reader.info.file_size,
        'matched_raw_bytes': matched_raw_bytes,
        'stop_reason': 'source_eof' if reader.offset == reader.info.file_size else stop_reason}


def _finish(conn, live, state, cursor, details, delay=0):
    conn.execute('''UPDATE pipeline_queue SET state=%s,cursor=%s,error=NULL,claimed_by=NULL,heartbeat=now(),
      next_run_at=now()+(%s*interval '1 second'),completed_at=CASE WHEN %s IN ('completed','completed_with_gaps') THEN now() ELSE NULL END WHERE id=%s''',
      (state, Jsonb(cursor), delay, state, live['id']))
    conn.execute('''INSERT INTO pipeline_events(task_id,role,stage,state,details)
      VALUES(%s,'historical','existing_weak_date_snapshot_repair',%s,%s)''', (live['id'], state, Jsonb(details)))


def _monitor(live, manifest, asset):
    payload = live['payload']; cursor = dict(live['cursor']); ids = [row['candidate_key'] for row in manifest['targets']]
    with store.connection() as conn:
        locked = conn.execute('SELECT * FROM pipeline_queue WHERE id=%s FOR UPDATE', (live['id'],)).fetchone()
        if locked['state'] not in ACTIVE or locked['cursor'] != live['cursor']:
            return {'unchanged': True, 'state': locked['state']}
        children = conn.execute("SELECT id,state FROM pipeline_queue WHERE kind='bulk_metadata_page' AND payload->>'job_id'=%s", (payload['job_id'],)).fetchall()
        pending = [row for row in children if row['state'] not in ('completed', 'failed', 'dead_letter', 'cancelled', 'completed_with_gaps')]
        if pending:
            _finish(conn, locked, 'waiting_children', cursor, {'phase': 'waiting_metadata', 'pending_metadata_pages': len(pending)}, 10)
            return dict(cursor, pending_metadata_pages=len(pending))
        rows = conn.execute('''SELECT c.candidate_key,s.submission_date_status,s.first_submitted_at,s.target_membership
          FROM research_candidates c LEFT JOIN paper_index_state s ON s.candidate_id=c.id WHERE c.candidate_key=ANY(%s)''', (ids,)).fetchall()
        verified = [row for row in rows if row['submission_date_status'] in VERIFIED and row['first_submitted_at']]
        weak = [row['candidate_key'][6:] for row in rows if row['submission_date_status'] not in VERIFIED and row['submission_date_status'] != 'date_conflict_needs_review']
        conflict = [row['candidate_key'] for row in rows if row['submission_date_status'] == 'date_conflict_needs_review']
        repair_id = cursor.get('record_repair_task_id')
        if weak and not repair_id:
            repair_id = history.enqueue(conn, 'historical', 'arxiv_record_repair', 'existing-date-missing:' + live['id'],
                {'ids': weak, 'campaign_id': payload['campaign_id'], 'force': False, 'priority': 'bulk_bootstrap',
                 'reference_scope': {'kind': KIND, 'parent_task_id': live['id'], 'manifest_sha256': payload['manifest_sha256'],
                    'reason': 'Still weak after cached archive scan; existing provider bootstrap gate remains authoritative'}})
            cursor.update(phase='waiting_record_repair', record_repair_task_id=repair_id)
        if repair_id:
            child = conn.execute('SELECT state,error FROM pipeline_queue WHERE id=%s', (repair_id,)).fetchone()
            if child['state'] in ACTIVE:
                _finish(conn, locked, 'waiting_children', cursor, {'phase': 'waiting_record_repair', 'still_weak': len(weak)}, 30)
                return cursor
        ledger_count = conn.execute('SELECT count(*) AS n FROM bulk_snapshot_record_ids WHERE snapshot_id=%s', (asset['id'],)).fetchone()['n']
        details = {'requested_existing_ids': len(ids), 'verified_dates': len(verified),
            'verified_in_target': sum(row['target_membership'] == 'in_target' for row in verified),
            'verified_out_of_target': sum(row['target_membership'] == 'out_of_target' for row in verified),
            'missing_candidate_ids': sorted(set(ids) - {row['candidate_key'] for row in rows}),
            'remaining_weak_ids': weak, 'date_conflicts': conflict,
            'original_selected_ledger_count': ledger_count,
            'original_selected_ledger_count_unchanged': ledger_count == manifest['original_selected_ledger_count'],
            'archive_missing_ids': sorted(set(key[6:] for key in ids) - set(cursor.get('found_ids', []))),
            'source_parse_errors': cursor.get('parse_errors', 0), 'network_calls_in_local_scan': 0,
            'independent_whole_window_coverage_verified': False}
        good = (len(verified) == len(ids) and details['original_selected_ledger_count_unchanged']
                and not cursor.get('parse_errors') and all(row['state'] == 'completed' for row in children))
        state = 'completed' if good else 'completed_with_gaps'
        cursor.update(phase='completed', result=details)
        _finish(conn, locked, state, cursor, details)
        conn.execute("UPDATE research_jobs SET status=%s,stage='existing_weak_dates_reconciled',checkpoint=%s,last_success_at=now() WHERE id=%s", (state, Jsonb(details), payload['job_id']))
        return cursor


def process(task):
    started = time.monotonic()
    live = store.one('SELECT * FROM pipeline_queue WHERE id=%s', (task['id'],))
    if not live or live['kind'] != KIND: raise ValueError('Persisted existing-date repair task required')
    if live['state'] not in ACTIVE: return {'unchanged': True, 'state': live['state']}
    payload = live['payload']; asset = store.one('SELECT * FROM bulk_snapshot_assets WHERE id=%s', (payload['snapshot_id'],))
    if not asset or not complete_receipt(asset): raise ValueError('Official snapshot receipt is incomplete')
    manifest_started = time.monotonic()
    manifest = _manifest(payload, asset); cursor = dict(live['cursor'])
    timings = {'manifest_load_seconds': round(time.monotonic() - manifest_started, 6)}
    if cursor.get('phase') in ('waiting_metadata', 'waiting_record_repair'):
        return _monitor(live, manifest, asset)
    with _LOCK:
        cached_reader = _READERS.get(live['id'])
    opened = time.monotonic()
    reader = _reader(live['id'], asset, cursor)
    timings.update(reader_open_seconds=round(time.monotonic() - opened, 6), reader_reused=reader is cached_reader)
    try:
        with reader.lock:
            reader.check()
            batch_started = time.monotonic()
            found = _batch(reader, asset, manifest, max(1, min(MAX_BATCH_LINES, int(payload.get('batch_lines', BATCH_LINES)))))
            timings['batch_seconds'] = round(time.monotonic() - batch_started, 6)
            handoff_started = time.monotonic()
            # The frozen manifest allows only already-existing candidate keys.
            existing = {row['candidate_key'] for row in store.rows('SELECT candidate_key FROM research_candidates WHERE kind=\'paper\' AND candidate_key=ANY(%s)', ([row['candidate_key'] for row in found['candidates']],))}
            candidates = [row for row in found['candidates'] if row['candidate_key'] in existing]
            packets = scanner.write_candidate_batches(asset, candidates)
            updated = dict(cursor, phase='waiting_metadata' if found['eof'] else 'scanning',
                snapshot_id=asset['id'], archive_sha256=asset['archive_sha256'],
                manifest_sha256=payload['manifest_sha256'], line_number=reader.line_number,
                member_byte_offset=reader.offset, last_record=found['last_record'] or cursor.get('last_record'),
                found_ids=sorted(set(cursor.get('found_ids', [])) | set(found['found_ids'])),
                parse_errors=int(cursor.get('parse_errors', 0)) + len(found['errors']),
                queued_candidates=int(cursor.get('queued_candidates', 0)) + len(candidates))
            with store.connection() as conn:
                locked = conn.execute('SELECT * FROM pipeline_queue WHERE id=%s FOR UPDATE', (live['id'],)).fetchone()
                if locked['state'] not in ACTIVE or locked['cursor'] != live['cursor']:
                    close_reader(live['id']); return {'unchanged': True, 'state': locked['state']}
                conn.execute('''INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role)
                  VALUES(%s,'backfill','pipeline_managed','existing_weak_date_snapshot_scan',%s,%s,'pipeline_reference') ON CONFLICT DO NOTHING''',
                  (payload['job_id'], Jsonb({'provider': KIND, 'snapshot_id': asset['id'], 'manifest_sha256': payload['manifest_sha256'], 'existing_ids_only': True}), Jsonb({'network_requests': 0, 'whole_task_item_limit': None})))
                for packet in packets:
                    history.enqueue(conn, 'normalization', 'bulk_metadata_page', 'existing-date-bulk:' + live['id'] + ':' + str(cursor.get('line_number', 0)) + ':' + packet['candidate_sha256'],
                        dict(packet, job_id=payload['job_id'], snapshot_id=asset['id'], archive_sha256=asset['archive_sha256'],
                            member_name=asset['member_name'], priority='bulk_bootstrap',
                            coverage={'provider': KIND, 'parent_task_id': live['id'], 'manifest_sha256': payload['manifest_sha256'],
                                'existing_ids_only': True, 'original_selected_ledger_untouched': True,
                                'source_url': asset['source_manifest']['source_url']}))
                timings.update(handoff_seconds=round(time.monotonic() - handoff_started, 6),
                    total_before_commit_seconds=round(time.monotonic() - started, 6))
                _finish(conn, locked, 'waiting_children' if found['eof'] else 'queued', updated,
                    {'lines': found['lines'], 'line_number': reader.line_number, 'matched_existing_records': len(candidates),
                     'missing_existing_candidates_not_created': sorted(set(row['candidate_key'] for row in found['candidates']) - existing),
                     'source_errors': found['errors'], 'phase': updated['phase'], 'original_scan_ledgers_modified': False,
                     'matched_raw_bytes': found['matched_raw_bytes'], 'stop_reason': found['stop_reason'],
                     'timings': timings}, 2 if found['eof'] else 0)
            if found['eof']: close_reader(live['id'])
            return updated
    except Exception:
        close_reader(live['id']); raise
