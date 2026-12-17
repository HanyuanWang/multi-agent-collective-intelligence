"""Read-only bounded replay of the verified ZIP's source-ID collisions.

Keep at most 32 MB/10k source lines in memory, use the read-only source-ID
SQLite inventory for first-occurrence lookup, and retain only collision proof.
The second ZIP pass collects original first records. No gates or source files
are edited and no full JSONL member is extracted to disk.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from rt_agent import bulk_snapshot_scan as scanner, paper_dedup, store
from rt_agent.snapshot_proof import complete_receipt

HEADER = re.compile(rb'^\s*\{\s*"id"\s*:\s*"([^"\\]+)"')


def source_id(raw, line):
    match = HEADER.match(raw[3:] if line == 1 and raw.startswith(b'\xef\xbb\xbf') else raw)
    value = match[1].decode('ascii') if match else json.loads(raw.decode('utf-8-sig'))['id']
    canonical = paper_dedup.normalize_arxiv(value)
    if not canonical:
        raise ValueError('Invalid native source identity at line ' + str(line))
    return value, canonical


def proof(raw, line, offset, asset, scope):
    record = json.loads(raw.decode('utf-8-sig' if line == 1 else 'utf-8'))
    raw_id, canonical = source_id(raw, line)
    versions = record.get('versions') or []
    header_id, _, cats, first = scanner._record_header(record)
    if header_id != canonical:
        raise ValueError('Native source header and canonical source ID disagree')
    v1 = next((v for v in versions if isinstance(v, dict) and v.get('version') == 'v1'
               and scanner._date(v.get('created')) == first and first is not None), None)
    in_categories = bool(set(cats) & set(scope['categories']))
    in_dates = bool(first and scope['start_date'] <= first[:10] <= scope['end_date'])
    return {'raw_source_id': raw_id, 'normalized_arxiv_id': canonical,
            'line_number': line, 'member_byte_offset': offset, 'raw_record_bytes': len(raw),
            'raw_record_sha256': hashlib.sha256(raw).hexdigest(),
            'native_v1_created': v1.get('created') if v1 else None, 'v1_date_utc': first,
            'categories': cats, 'title': record.get('title'), 'native_version_history': versions,
            'in_target_categories': in_categories, 'in_target_first_submission_window': in_dates,
            'v1_date_unknown': first is None,
            'selected_target_record': in_categories and (first is None or in_dates),
            'source_url': asset['source_manifest']['source_url'], 'snapshot_asset_id': asset['id'],
            'archive_sha256': asset['archive_sha256'], 'member': asset['member_name']}


def audit(snapshot_id='cornell-arxiv-v310'):
    started = time.monotonic()
    asset = store.one('SELECT * FROM bulk_snapshot_assets WHERE id=%s', (snapshot_id,))
    scan = store.one('SELECT * FROM bulk_snapshot_scans WHERE snapshot_id=%s ORDER BY completed_at DESC NULLS LAST LIMIT 1', (snapshot_id,))
    if not complete_receipt(asset) or not scan:
        raise ValueError('Complete verified source archive and durable scan ledger required')
    path = scanner._approved(asset['archive_path'])
    audit_path = scanner._approved(scan['cursor']['audit_path'])
    original_stat = path.stat()
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b''):
            digest.update(block)
    if digest.hexdigest() != asset['archive_sha256'] or original_stat.st_size != asset['archive_bytes']:
        raise ValueError('Original ZIP differs from its verified receipt')
    scope = scan['cursor']['target_scope']
    collisions = {}
    line = offset = 0
    batch = []
    batch_bytes = 0
    next_progress = 200000
    with closing(sqlite3.connect(audit_path.as_uri() + '?mode=ro', uri=True)) as db:
        meta = dict(db.execute('SELECT key,value FROM scan_meta'))
        if meta.get('archive_sha256') != asset['archive_sha256']:
            raise ValueError('SQLite source-ID inventory belongs to a different archive')

        def inspect_batch():
            ids = list(dict.fromkeys(item[0] for item in batch))
            first_lines = {}
            for index in range(0, len(ids), 800):
                selected = ids[index:index + 800]
                first_lines.update(db.execute('SELECT arxiv_id,first_line FROM source_ids WHERE arxiv_id IN (' +
                                               ','.join('?' for _ in selected) + ')', selected))
            for canonical, number, byte_offset, raw in batch:
                first = first_lines.get(canonical)
                if first is None:
                    raise ValueError('Original source ID is missing from immutable scan inventory')
                if first != number:
                    entry = collisions.setdefault(canonical, {'normalized_arxiv_id': canonical,
                        'source_first_line': first, 'duplicate_records': []})
                    entry['duplicate_records'].append(proof(raw, number, byte_offset, asset, scope))

        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo(asset['member_name'])
            if info.CRC != asset['member_crc32'] or info.file_size != asset['member_uncompressed_bytes']:
                raise ValueError('Original source member differs from archive receipt')
            with archive.open(info) as source:
                for raw in source:
                    line += 1
                    _, canonical = source_id(raw, line)
                    batch.append((canonical, line, offset, raw))
                    offset += len(raw)
                    batch_bytes += len(raw)
                    if len(batch) >= 10000 or batch_bytes >= 32 * 1024 * 1024:
                        inspect_batch(); batch.clear(); batch_bytes = 0
                    if line >= next_progress:
                        print(json.dumps({'phase': 'collision_replay', 'lines': line, 'colliding_ids': len(collisions),
                                          'seconds': round(time.monotonic() - started, 1)}), flush=True)
                        next_progress += 200000
            if batch:
                inspect_batch(); batch.clear()
            wanted = {entry['source_first_line']: key for key, entry in collisions.items()}
            if wanted:
                offset = 0
                with archive.open(info) as source:
                    for number, raw in enumerate(source, 1):
                        if number in wanted:
                            key = wanted.pop(number)
                            collisions[key]['first_record'] = proof(raw, number, offset, asset, scope)
                            if not wanted:
                                break
                        offset += len(raw)
            if wanted:
                raise ValueError('A collision first record was not found in original member')
        selected_collision_ids = []
        for key, entry in collisions.items():
            matched = db.execute('SELECT first_line,first_submitted_at,categories,date_status FROM matched_ids WHERE arxiv_id=?', (key,)).fetchone()
            entry['selected_source_inventory'] = ({'first_line': matched[0], 'first_submitted_at': matched[1],
                                                    'categories': json.loads(matched[2]), 'date_status': matched[3]} if matched else None)
            if matched:
                selected_collision_ids.append(key)
            first = entry['first_record']
            entry['all_raw_source_ids_identical'] = all(item['raw_source_id'] == first['raw_source_id'] for item in entry['duplicate_records'])
            entry['all_source_record_bytes_identical'] = all(item['raw_record_sha256'] == first['raw_record_sha256'] for item in entry['duplicate_records'])
        source_unique = db.execute('SELECT count(*) FROM source_ids').fetchone()[0]
        selected_unique = db.execute('SELECT count(*) FROM matched_ids').fetchone()[0]
    if (path.stat().st_size, path.stat().st_mtime_ns) != (original_stat.st_size, original_stat.st_mtime_ns):
        raise ValueError('Original ZIP changed during independent audit')
    duplicate_lines = sum(len(entry['duplicate_records']) for entry in collisions.values())
    alias_collision_ids = [key for key, entry in collisions.items() if not entry['all_raw_source_ids_identical']]
    report = {'schema_version': 'source-collision-replay-1', 'checked_at': store.timestamp(),
        'snapshot_asset_id': snapshot_id, 'archive_path': str(path), 'archive_sha256': asset['archive_sha256'],
        'member_name': asset['member_name'], 'member_crc32': asset['member_crc32'],
        'source_id_inventory_path': str(audit_path), 'scan_task_id': scan['id'], 'scan_state_unchanged': scan['state'],
        'target_scope': scope, 'observed_source_lines': line, 'source_unique_ids': source_unique,
        'selected_source_unique_ids': selected_unique, 'ledger_duplicate_lines': scan['duplicate_records'],
        'observed_duplicate_lines': duplicate_lines, 'colliding_source_ids': len(collisions),
        'normalization_alias_collision_ids': alias_collision_ids, 'selected_target_collision_ids': selected_collision_ids,
        'any_collision_record_matches_target': any(record['selected_target_record'] for entry in collisions.values()
            for record in [entry['first_record']] + entry['duplicate_records']),
        'all_duplicate_record_bytes_identical': all(entry['all_source_record_bytes_identical'] for entry in collisions.values()),
        'source_lines_minus_unique_equals_duplicate_lines': line - source_unique == duplicate_lines,
        'ledger_replay_agrees': line == scan['total_records'] and duplicate_lines == scan['duplicate_records'],
        'collisions': sorted(collisions.values(), key=lambda entry: entry['source_first_line']),
        'elapsed_seconds': round(time.monotonic() - started, 3),
        'boundary': 'Read-only exact original ZIP replay. This evidence does not modify gates or claim independent whole-window coverage.'}
    target = ROOT / 'data/acceptance' / ('snapshot-duplicate-audit-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + store.identifier() + '.json')
    with target.open('x', encoding='utf-8') as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
    print(json.dumps({'evidence_path': str(target), 'observed_source_lines': line,
        'observed_duplicate_lines': duplicate_lines, 'colliding_source_ids': len(collisions),
        'normalization_alias_collision_count': len(alias_collision_ids), 'selected_target_collision_count': len(selected_collision_ids),
        'any_collision_record_matches_target': report['any_collision_record_matches_target'],
        'all_duplicate_record_bytes_identical': report['all_duplicate_record_bytes_identical'],
        'ledger_replay_agrees': report['ledger_replay_agrees'], 'elapsed_seconds': report['elapsed_seconds']}), flush=True)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--snapshot-id', default='cornell-arxiv-v310')
    audit(parser.parse_args().snapshot_id)
