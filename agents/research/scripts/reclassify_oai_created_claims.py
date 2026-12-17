"""Dry default: reclassify only persisted, weak structured-OAI created claims.

This maintenance operation does not edit source metadata or index dates. After
an immutable backup, --apply enqueues ordinary 50-record normalization pages.
The date resolver then withholds unsupported dates while retaining any stronger
proof that arrives before a page is processed. No source request is made.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException
from psycopg.types.json import Jsonb
from rt_agent import history, monitor_store as ms, paper_dedup, store, submission_dates

POLICY = 'arxiv-structured-created-is-not-v1-20261103.1'
PREFIX = 'oai-created-reclassification:'
BATCH_SIZE = 50
PROTECTED = submission_dates.VERIFIED | {'date_conflict_needs_review'}


def immutable(prefix, data, output_dir=None):
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, default=str).encode('utf-8')
    folder = Path(output_dir) if output_dir is not None else ROOT / 'data/acceptance'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (prefix + '-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + store.identifier() + '.json')
    with path.open('xb') as output:
        output.write(raw)
        output.flush()
        os.fsync(output.fileno())
    return {'path': str(path.resolve()), 'sha256': hashlib.sha256(raw).hexdigest()}


def created_claim(metadata, candidate_key):
    """Recover omitted legacy created fields only from retained native XML."""
    created = submission_dates.day(metadata.get('source_created_at') or metadata.get('created'))
    if created is not None:
        return created, {'basis': 'persisted_source_created_field'}
    raw = metadata.get('raw_metadata_xml')
    if not isinstance(raw, str) or not 0 < len(raw.encode('utf-8')) <= 2_000_000:
        return None, {'basis': 'original_created_field_not_proven'}
    try:
        root = SafeET.fromstring(raw)
        namespace = '{http://arxiv.org/OAI/arXiv/}'
        bodies = [node for node in root.iter() if node.tag == namespace + 'arXiv']
        if len(bodies) != 1:
            return None, {'basis': 'original_created_field_not_proven'}
        body = bodies[0]
        identifier = body.findtext(namespace + 'id')
        if identifier != candidate_key[6:]:
            return None, {'basis': 'original_created_xml_identity_mismatch'}
        values = body.findall(namespace + 'created')
        if len(values) != 1:
            return None, {'basis': 'original_created_field_not_proven'}
        literal = values[0].text
        created = submission_dates.day(literal)
        return created, {'basis': 'retained_original_arxiv_metadata_xml', 'source_created_literal': literal,
                         'raw_metadata_xml_sha256': hashlib.sha256(raw.encode('utf-8')).hexdigest()}
    except (ValueError, TypeError, SafeET.ParseError, DefusedXmlException):
        return None, {'basis': 'original_created_field_not_proven'}


def eligibility(row, start_date=history.START, end_date=history.END):
    """Confirm the current source's created claim; retain any prior weak date."""
    candidate = row['candidate']; version = row.get('current_version') or {}; state = row['index_state']
    key = candidate.get('candidate_key', '')
    if candidate.get('kind') != 'paper' or not key.startswith('arxiv:') or paper_dedup.normalize_arxiv(key) != key[6:]:
        return False, 'not_canonical_arxiv_paper'
    if state.get('submission_date_status') in PROTECTED:
        return False, 'strong_or_conflicting_date_preserved'
    indexed = submission_dates.day(state.get('index_date') or state.get('first_submitted_at'))
    if state.get('target_membership') != 'in_target' or indexed is None or not start_date <= str(indexed) <= end_date:
        return False, 'not_weak_dated_in_target'
    if (not version or version.get('id') != candidate.get('current_metadata_version')
            or version.get('candidate_id') != candidate.get('id')):
        return False, 'current_source_version_missing_or_mismatched'
    for label, metadata in (('canonical', candidate.get('metadata') or {}), ('version', version.get('metadata') or {})):
        if not submission_dates.is_structured_created_only(metadata):
            return False, label + '_not_structured_created_only'
        created, _ = created_claim(metadata, key)
        claim = submission_dates.day(metadata.get('first_submitted_at') or metadata.get('first_submission_date') or metadata.get('created'))
        if created is None or claim != created:
            return False, label + '_original_created_claim_not_confirmed'
    return True, 'confirmed_structured_created_only'


def _rows(conn, apply, start_date, end_date):
    # The large, strongly verified bulk index is excluded before JSON metadata
    # is read. A canonical merge can retain old source flags, so eligibility
    # also checks the immutable current source-version metadata independently.
    rows = conn.execute('''SELECT to_jsonb(c) candidate,to_jsonb(v) current_version,to_jsonb(s) index_state
      FROM research_candidates c JOIN paper_index_state s ON s.candidate_id=c.id
      LEFT JOIN candidate_versions v ON v.id=c.current_metadata_version AND v.candidate_id=c.id
      WHERE c.kind='paper' AND c.candidate_key LIKE 'arxiv:%%'
        AND s.submission_date_status<>ALL(%s) AND s.target_membership='in_target'
        AND COALESCE(s.index_date,s.first_submitted_at) BETWEEN %s::date AND %s::date
      ''' + (' ORDER BY c.candidate_key FOR UPDATE OF c' if apply else ' ORDER BY c.id'),
      (sorted(PROTECTED), start_date, end_date)).fetchall()
    if apply:
        _refresh_locked_index_states(conn, rows)
    return rows


def _refresh_locked_index_states(conn, rows):
    # Match source-ingest candidate_key locks first, then the candidate_id order
    # used by taxonomy/index writers. Refresh the second locked read so stronger
    # evidence committed while acquiring these locks cannot be reclassified.
    states = conn.execute('''SELECT to_jsonb(s) index_state FROM paper_index_state s
      WHERE candidate_id=ANY(%s) ORDER BY candidate_id FOR UPDATE''',
      ([row['candidate']['id'] for row in rows],)).fetchall()
    by_id = {item['index_state']['candidate_id']: item['index_state'] for item in states}
    for row in rows:
        row['index_state'] = by_id.get(row['candidate']['id'], {})


def _existing(conn):
    # An identity-key range reads only this policy's small maintenance set;
    # never inspect every metadata_page payload in the production queue.
    return conn.execute('''SELECT * FROM pipeline_queue WHERE identity_key>=%s AND identity_key<%s
      ORDER BY id''', (PREFIX, PREFIX[:-1] + ';')).fetchall()


def reclassify(apply=False, output_dir=None, start_date=history.START, end_date=history.END):
    if submission_dates.day(start_date) is None or submission_dates.day(end_date) is None or start_date > end_date:
        raise ValueError('A valid, ordered date scope is required')
    with store.connection() as conn:
        if not apply:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        rows = _rows(conn, apply, start_date, end_date)
        accepted = []; excluded = []
        for row in rows:
            eligible, reason = eligibility(row, start_date, end_date)
            if eligible:
                accepted.append(row)
            else:
                excluded.append({'candidate_id': row['candidate']['id'], 'candidate_key': row['candidate']['candidate_key'], 'reason': reason})
        existing = _existing(conn)
        covered = {}
        for task in existing:
            if task['payload'].get('reclassification_policy') != POLICY:
                continue
            for version_id in task['payload'].get('original_current_version_ids', []):
                covered.setdefault(version_id, []).append({'task_id': task['id'], 'state': task['state']})
        pending = [row for row in accepted if row['current_version']['id'] not in covered]
        result = {'checked_at': store.timestamp(), 'policy': POLICY, 'dry_run': not apply, 'applied': False,
          'scope': {'start_date': start_date, 'end_date': end_date}, 'batch_size': BATCH_SIZE,
          'scanned_weak_dated_arxiv_rows': len(rows), 'selected_count': len(accepted),
          'newly_selected_count': len(pending), 'already_enqueued_count': len(accepted) - len(pending),
          'selection_counts_by_metadata_source': dict(Counter((row['candidate']['metadata'] or {}).get('metadata_source', '') for row in accepted)),
          'selection_counts_by_date_status': dict(Counter(row['index_state'].get('submission_date_status', '') for row in accepted)),
          'scanned_counts_by_metadata_source': dict(Counter((row['candidate']['metadata'] or {}).get('metadata_source', '') for row in rows)),
          'excluded_counts_by_metadata_source': dict(Counter((row['candidate']['metadata'] or {}).get('metadata_source', '') for row in rows if row not in accepted)),
          'excluded_counts': dict(Counter(item['reason'] for item in excluded)), 'excluded_rows': excluded,
          'selected': [{'candidate_id': row['candidate']['id'], 'candidate_key': row['candidate']['candidate_key'],
                        'current_version_id': row['current_version']['id'],
                        'indexed_date': row['index_state'].get('index_date') or row['index_state'].get('first_submitted_at'),
                        'original_created_proof': created_claim(row['current_version']['metadata'], row['candidate']['candidate_key'])[1],
                        'existing_tasks': covered.get(row['current_version']['id'], [])} for row in accepted],
          'queue_ids': [], 'network_requests': 0, 'source_metadata_modified': False,
          'existing_tasks_resumed_or_modified': False, 'index_dates_directly_modified': False}
        if apply and pending:
            candidate_ids = [row['candidate']['id'] for row in pending]
            version_ids = [row['current_version']['id'] for row in pending]
            observations = conn.execute('''SELECT * FROM candidate_observations WHERE candidate_id=ANY(%s)
              AND version_id=ANY(%s) ORDER BY candidate_id,id''', (candidate_ids, version_ids)).fetchall()
            original_jobs = conn.execute('SELECT * FROM research_jobs WHERE id=ANY(%s) ORDER BY id',
                                         (sorted({row['job_id'] for row in observations}),)).fetchall()
            # All selected candidate/index rows remain locked through backup
            # and enqueue. A concurrent source promotion is rechecked by the
            # ordinary resolver when a queued page is eventually normalized.
            backup = immutable('before-oai-created-reclassification',
              {'policy': POLICY, 'scope': result['scope'], 'rows': pending,
               'original_created_proofs': [{'candidate_key': row['candidate']['candidate_key'],
                    'current_version_id': row['current_version']['id'],
                    **created_claim(row['current_version']['metadata'], row['candidate']['candidate_key'])[1]} for row in pending],
               'current_version_observations': observations, 'original_jobs': original_jobs,
               'existing_policy_tasks': existing}, output_dir)
            raw = Path(backup['path']).read_bytes()
            if hashlib.sha256(raw).hexdigest() != backup['sha256']:
                raise ValueError('Reclassification backup integrity check failed')
            result['backup'] = backup
            job_id = ms.digest([POLICY, sorted(version_ids)])[:32]
            conn.execute('''INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role)
              VALUES(%s,'backfill','pipeline_managed','oai_created_claim_reclassification',%s,%s,'normalization')
              ON CONFLICT(id) DO NOTHING''',
              (job_id, Jsonb({'provider': 'local_normalization', 'policy': POLICY,
                             'no_network': True, 'original_metadata_only': True, 'backup': backup}),
               Jsonb({'whole_task_item_limit': None, 'batch_size': BATCH_SIZE, 'network_requests': 0})))
            result['job_id'] = job_id
            for offset in range(0, len(pending), BATCH_SIZE):
                batch = pending[offset:offset + BATCH_SIZE]
                originals = [{'candidate_id': row['candidate']['id'], 'candidate_key': row['candidate']['candidate_key'],
                              'current_version_id': row['current_version']['id'],
                              'metadata_hash': row['current_version']['metadata_hash'],
                              'source_url': row['current_version']['source_url']} for row in batch]
                # Reuse the exact immutable source version, not a canonical
                # merge containing fields from other observations. No invented
                # retrieval time, date claim, author mapping or source receipt.
                candidates = [{'url': row['current_version']['source_url'], 'kind': row['candidate']['kind'],
                               'title': row['current_version']['metadata'].get('title') or row['candidate']['title'],
                               'metadata': row['current_version']['metadata']} for row in batch]
                ids = [row['current_version']['id'] for row in batch]
                identity = PREFIX + ms.digest([POLICY, sorted(ids)])
                queue_id = history.enqueue(conn, 'normalization', 'metadata_page', identity,
                    {'job_id': job_id, 'priority': 'bulk_bootstrap', 'candidates': candidates,
                     'reclassification_policy': POLICY, 'original_current_version_ids': ids,
                     'coverage': {'provider': 'local_normalization', 'policy': POLICY,
                                  'backup': backup, 'original_source_versions': originals,
                                  'network_requests': 0, 'source_freshness_advanced': False,
                                  'boundary': 'Reclassify persisted structured-OAI created claims; preserve source metadata and stronger v1 evidence.'}})
                result['queue_ids'].append(queue_id)
            result['applied'] = True
    result['proof'] = immutable('oai-created-reclassification-' + ('applied' if apply else 'dry-run'), result, output_dir)
    print(json.dumps({key: result[key] for key in ('dry_run', 'applied', 'selected_count', 'newly_selected_count',
                                                  'already_enqueued_count', 'queue_ids', 'proof')}, ensure_ascii=False), flush=True)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Back up and enqueue confirmed rows; default only writes a dry-run proof.')
    args = parser.parse_args()
    reclassify(apply=args.apply)
