"""Immutable read-only observation of a native existing-date repair task."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from rt_agent import snapshot_existing_date_repair as repair, store


def observe(task_id, light=False):
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        task = conn.execute('SELECT * FROM pipeline_queue WHERE id=%s', (task_id,)).fetchone()
        if not task or task['kind'] != repair.KIND:
            raise ValueError('An existing-date repair task is required')
        payload = task['payload']
        asset = conn.execute('SELECT * FROM bulk_snapshot_assets WHERE id=%s', (payload['snapshot_id'],)).fetchone()
        manifest = repair._manifest(payload, asset)
        keys = [row['candidate_key'] for row in manifest['targets']]
        status = conn.execute('''SELECT s.submission_date_status,s.target_membership,count(*) AS n
            FROM research_candidates c LEFT JOIN paper_index_state s ON s.candidate_id=c.id
            WHERE c.candidate_key=ANY(%s) GROUP BY s.submission_date_status,s.target_membership
            ORDER BY s.submission_date_status,s.target_membership''', (keys,)).fetchall()
        children = conn.execute('''SELECT kind,state,count(*) AS n FROM pipeline_queue
            WHERE payload->>'job_id'=%s GROUP BY kind,state ORDER BY kind,state''', (payload['job_id'],)).fetchall()
        events = conn.execute('''SELECT id,created_at,stage,state,details FROM pipeline_events
            WHERE task_id=%s ORDER BY id DESC LIMIT20'''.replace('LIMIT20', 'LIMIT 20'), (task_id,)).fetchall()
        job = conn.execute('SELECT * FROM research_jobs WHERE id=%s', (payload['job_id'],)).fetchone()
        selected = conn.execute('SELECT count(*) AS n FROM bulk_snapshot_record_ids WHERE snapshot_id=%s', (asset['id'],)).fetchone()['n']
        sample_keys = ['arxiv:0905.4950', 'arxiv:1307.2965', 'arxiv:1312.0925', 'arxiv:1503.00694', 'arxiv:1601.08057']
        samples = conn.execute('''SELECT c.id,c.candidate_key,c.current_metadata_version,
            c.metadata->>'first_submitted_at' AS current_metadata_claim,s.first_submitted_at,s.submission_date_status,
            s.target_membership,s.submission_date_evidence,
            (SELECT count(*) FROM candidate_versions v WHERE v.candidate_id=c.id) AS retained_metadata_versions
            FROM research_candidates c LEFT JOIN paper_index_state s ON s.candidate_id=c.id
            WHERE c.candidate_key=ANY(%s) ORDER BY c.candidate_key''', (sample_keys,)).fetchall()
        raw_child = None
        if task['cursor'].get('record_repair_task_id'):
            raw_child = conn.execute('SELECT * FROM pipeline_queue WHERE id=%s', (task['cursor']['record_repair_task_id'],)).fetchone()
        current_weak = None if light else repair._target_rows(conn, manifest['target_start'], manifest['target_end'])
    return {'checked_at': store.timestamp(), 'task': task, 'job': job, 'frozen_target_count': len(keys),
        'original_manifest_sha256': payload['manifest_sha256'], 'source_archive_sha256': asset['archive_sha256'],
        'frozen_date_status_groups': status, 'native_children': children, 'recent_native_events': events,
        'raw_record_repair_child': raw_child, 'current_weak_target_arxiv_count': None if light else len(current_weak),
        'new_weak_keys_outside_frozen_scope': None if light else sorted(set(row['candidate_key'] for row in current_weak) - set(keys)),
        'global_weak_inventory_skipped_in_light_observation': light,
        'sample_records': samples, 'original_selected_ledger_count': selected,
        'original_selected_ledger_count_unchanged': selected == manifest['original_selected_ledger_count'],
        'production_database_mutations': 0, 'network_requests': 0,
        'boundary': 'One frozen existing-ID repair scope; later arrivals and non-arXiv publication-date evidence remain separate.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('task_id'); parser.add_argument('--light', action='store_true'); args = parser.parse_args()
    report = observe(args.task_id, args.light)
    target = ROOT / 'data/acceptance' / ('existing-date-repair-status-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    with target.open('x', encoding='utf-8') as output:
        json.dump(report, output, ensure_ascii=False, indent=2, default=str)
    cursor = report['task']['cursor']
    print(json.dumps({'record': str(target), 'record_sha256': hashlib.sha256(target.read_bytes()).hexdigest(),
        'task_id': args.task_id, 'state': report['task']['state'], 'error': report['task']['error'],
        'phase': cursor.get('phase'), 'line_number': cursor.get('line_number'),
        'member_byte_offset': cursor.get('member_byte_offset'), 'found_ids': len(cursor.get('found_ids', [])),
        'queued_candidates': cursor.get('queued_candidates'), 'source_parse_errors': cursor.get('parse_errors'),
        'frozen_date_status_groups': report['frozen_date_status_groups'], 'native_children': report['native_children'],
        'current_weak_target_arxiv_count': report['current_weak_target_arxiv_count'],
        'new_weak_keys_outside_frozen_scope': report['new_weak_keys_outside_frozen_scope'],
        'original_selected_ledger_count': report['original_selected_ledger_count'],
        'original_selected_ledger_count_unchanged': report['original_selected_ledger_count_unchanged']}, ensure_ascii=False, default=str))
