"""Read-only v1 checks for five existing weak-date records in a verified ZIP.

Only the five matching source records are retained in a new acceptance JSON.
The complete archive is streamed in place and is never extracted to C:.
"""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from rt_agent import bulk_snapshot_scan as scanner, store

DIAGNOSTIC = ROOT / 'data/acceptance/target-date-quality-20261103T132007577370Z.json'
DIAGNOSTIC_SHA = '3d1d2b182bfd94fcaf36c84551b159c0bd2bbb0f62fe8cd745dc6475203561f3'
ASSET_ID = 'cornell-arxiv-v310'
EXPECTED_SHA = 'dcaa03258d7f1767520d4c73d0d3a1577712bc7073b69c07778a5833dc6f5795'
EXPECTED_IDS = ['0905.4950', '1307.2965', '1312.0925', '1503.00694', '1601.08057']


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def run():
    started = time.monotonic()
    diagnostic_bytes = DIAGNOSTIC.read_bytes()
    if sha(diagnostic_bytes) != DIAGNOSTIC_SHA:
        raise ValueError('Original weak-date diagnostic SHA differs')
    diagnostic = json.loads(diagnostic_bytes)
    examples = {row['candidate_key'].removeprefix('arxiv:'): row
                for row in diagnostic['five_old_identifier_examples']}
    if set(examples) != set(EXPECTED_IDS):
        raise ValueError('Sample IDs differ from the separately recorded five examples')
    with store.connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        asset = conn.execute('SELECT * FROM bulk_snapshot_assets WHERE id=%s', (ASSET_ID,)).fetchone()
    if not asset or asset.get('archive_sha256') != EXPECTED_SHA:
        raise ValueError('Selected verified official archive receipt differs')
    path, original_stat, archive, info = scanner._verify_asset(asset)
    print(json.dumps({'stage': 'archive_SHA_and_receipt_verified', 'archive_sha256': asset['archive_sha256'],
        'archive_bytes': original_stat.st_size, 'member_bytes': info.file_size,
        'elapsed_seconds': round(time.monotonic() - started, 3)}), flush=True)
    found = {}
    line_number = 0
    next_report = time.monotonic() + 30
    try:
        with archive.open(info, 'r') as stream:
            while len(found) < len(examples):
                offset = stream.tell()
                raw = stream.readline(scanner.MAX_LINE_BYTES + 1)
                if not raw:
                    break
                line_number += 1
                if len(raw) > scanner.MAX_LINE_BYTES:
                    raise ValueError('Source line exceeds bounded record size; refusing an incomplete sample audit')
                # Use the native leading ID solely to avoid parsing millions of
                # unrelated JSON records. Dates come only from matched records.
                header = re.match(rb'\s*\{\s*"id"\s*:\s*"([^"\r\n]+)"', raw[:256])
                if header:
                    identifier = header[1].decode('utf-8')
                else:
                    identifier = json.loads(raw.decode('utf-8-sig' if offset == 0 else 'utf-8')).get('id')
                if identifier in examples:
                    if identifier in found:
                        raise ValueError('A duplicate sample identity appeared before the five-source audit finished')
                    record = json.loads(raw.decode('utf-8-sig' if offset == 0 else 'utf-8'))
                    if record.get('id') != identifier:
                        raise ValueError('Prefix identifier does not equal parsed native record identifier')
                    candidate = scanner.convert_record(record, asset, line_number, offset, sha(raw), len(raw))
                    native = candidate['metadata']
                    v1 = next((v for v in native['version_history'] if v['version'] == 'v1'), None)
                    if not v1 or not v1.get('date'):
                        raise ValueError('Native matching record does not carry an explicit valid v1 date')
                    prior = examples[identifier]
                    claim = str(prior.get('first_submitted_at') or prior.get('source_claimed_first'))[:10]
                    actual = v1['date'][:10]
                    item = {'arxiv_id': identifier, 'title': native['title'],
                        'prior_current_index_date': claim,
                        'prior_source_claimed_first': prior.get('source_claimed_first'),
                        'prior_metadata_version_id': prior['current_metadata_version'],
                        'prior_oai_metadata_prefix': prior.get('oai_metadata_prefix'),
                        'native_v1_date': v1['date'], 'native_v1_created_as_reported': v1.get('raw_date'),
                        'native_latest_version': native['arxiv_version'],
                        'native_latest_version_at': native['latest_version_at'],
                        'native_version_history': native['version_history'],
                        'native_first_submission_within_target': diagnostic['target_start'] <= actual <= diagnostic['target_end'],
                        'prior_first_claim_matches_native_v1': claim == actual,
                        'prior_first_claim_matches_any_native_version_date': any(str(v.get('date') or '')[:10] == claim for v in native['version_history']),
                        'prior_first_claim_matches_native_update_date': claim == str(record.get('update_date'))[:10],
                        'in_original_selected_snapshot_ledger': prior['in_original_selected_snapshot_ledger'],
                        'source_url': native['source_url'], 'source_version': native['source_version'],
                        'archive_path': str(path), 'archive_sha256': asset['archive_sha256'],
                        'metadata_locator': native['metadata_locator'],
                        'native_record': record,
                        'claim_boundary': 'Native cached source metadata only; no date inferred from identifier, no new network fetch and no database repair.'}
                    found[identifier] = item
                    print(json.dumps({'stage': 'native_sample_found', 'arxiv_id': identifier,
                        'native_v1_date': v1['date'], 'claimed_first': claim, 'latest': native['latest_version_at'],
                        'claim_matches_any_native_version': item['prior_first_claim_matches_any_native_version_date'],
                        'line_number': line_number, 'elapsed_seconds': round(time.monotonic() - started, 3)}), flush=True)
                if time.monotonic() >= next_report:
                    print(json.dumps({'stage': 'readonly_stream_progress', 'lines_read': line_number,
                        'member_offset': stream.tell(), 'found': len(found),
                        'elapsed_seconds': round(time.monotonic() - started, 3)}), flush=True)
                    next_report = time.monotonic() + 30
            final_offset = stream.tell()
    finally:
        archive.close()
    stat = path.stat()
    if (stat.st_size, stat.st_mtime_ns) != (original_stat.st_size, original_stat.st_mtime_ns):
        raise ValueError('Archive changed while the read-only stream was open')
    return {'checked_at': store.timestamp(), 'result': 'PASS_NATIVE_SAMPLE_AUDIT' if set(found) == set(examples) else 'MISSING_NATIVE_SAMPLES',
        'input_diagnostic_path': str(DIAGNOSTIC), 'input_diagnostic_sha256': DIAGNOSTIC_SHA,
        'official_snapshot_asset_id': ASSET_ID, 'archive_path': str(path), 'archive_sha256': asset['archive_sha256'],
        'archive_hash_and_member_receipt_reverified': True,
        'original_snapshot_verified_at': str(asset['verified_at']), 'source_url': scanner._source_url(asset['source_manifest']),
        'member_name': asset['member_name'], 'sample_ids_requested': EXPECTED_IDS,
        'sample_ids_found': sorted(found), 'sample_ids_missing': sorted(set(examples) - set(found)),
        'samples': [found[value] for value in EXPECTED_IDS if value in found],
        'lines_streamed_until_last_sample': line_number, 'member_offset_after_last_sample': final_offset,
        'elapsed_seconds': round(time.monotonic() - started, 3), 'network_requests': 0,
        'production_database_mutations': 0, 'complete_archive_extracted': False,
        'boundary': 'Five known samples only. The immutable verified ZIP remains in place on D:. Native v1 histories establish these five dates but do not establish all weak records have the same defect.'}


if __name__ == '__main__':
    report = run()
    target = ROOT / 'data/acceptance' / ('weak-date-native-sample-audit-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    with target.open('x', encoding='utf-8') as output:
        json.dump(report, output, ensure_ascii=False, indent=2, default=str)
    print(json.dumps({'result': report['result'], 'record': str(target), 'record_sha256': sha(target.read_bytes()),
        'samples': [{key: row[key] for key in ('arxiv_id','prior_current_index_date','native_v1_date','native_latest_version_at','prior_first_claim_matches_any_native_version_date')} for row in report['samples']],
        'network_requests': 0, 'production_database_mutations': 0, 'elapsed_seconds': report['elapsed_seconds']}, ensure_ascii=False), flush=True)
    raise SystemExit(0 if report['result'] == 'PASS_NATIVE_SAMPLE_AUDIT' else 2)
