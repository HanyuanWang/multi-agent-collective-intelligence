"""Read-only, bounded migration storage audit; never rewrites old DB paths.

Run after restore and before starting API/workers. Default checks at most25 rows
per source ledger plus three known GIM bodies, the frozen archive and one report.
Large files are explicitly deferred unless --hash-large-files is selected.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from rt_agent.storage_paths import stored_path


def digest_file(path):
    hasher = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            hasher.update(block)
    return hasher.hexdigest()


def fingerprint(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def inspect(row, *, maximum_hash_bytes, hash_large_files=False, prior=None):
    """Check one immutable DB source claim against its actual mounted file."""
    result = {'source': row, 'fingerprint': fingerprint(row), 'file_exists': False,
              'hash_verified': False, 'hash_deferred': False, 'reused_checkpoint': False}
    try:
        path = stored_path(row['path']).resolve(strict=True)
        result['access_path'] = str(path)
        if not path.is_file():
            raise ValueError('mapped_source_is_not_a_file')
        result['file_exists'] = True
        stat = path.stat()
        result['stat'] = {'size': stat.st_size, 'mtime_ns': stat.st_mtime_ns,
                          'device': stat.st_dev, 'inode': stat.st_ino}
        sha = row.get('sha256')
        if not isinstance(sha, str) or re.fullmatch('[a-f0-9]{64}', sha) is None:
            raise ValueError('source_SHA256_missing_or_invalid')
        if row.get('expected_bytes') is not None and stat.st_size != int(row['expected_bytes']):
            raise ValueError('source_byte_size_mismatch')
        if (prior and prior.get('fingerprint') == result['fingerprint'] and prior.get('hash_verified') is True
                and prior.get('actual_sha256') == sha and prior.get('access_path') == str(path)
                and prior.get('stat') == result['stat']):
            result.update(hash_verified=True, actual_sha256=sha, reused_checkpoint=True)
        elif stat.st_size > maximum_hash_bytes and not hash_large_files:
            result.update(hash_deferred=True, reason='large_source_requires_hash_large_files')
        else:
            result['actual_sha256'] = digest_file(path)
            after = path.stat()
            if (after.st_size, after.st_mtime_ns, after.st_dev, after.st_ino) != (stat.st_size, stat.st_mtime_ns, stat.st_dev, stat.st_ino):
                raise ValueError('source_changed_during_hash')
            if result['actual_sha256'] != sha:
                raise ValueError('source_SHA256_mismatch')
            result['hash_verified'] = True
    except (OSError, ValueError, TypeError, KeyError) as error:
        result['error'] = type(error).__name__ + ': ' + str(error)
    return result


def collect(limit):
    from rt_agent import store
    wanted = ['arxiv:2511.18850', 'arxiv:2607.08332', 'arxiv:2607.03935']
    rows = []
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='8s'")
        conn.execute("SET LOCAL work_mem='16MB'")
        snapshot = conn.execute('SELECT now() AS snapshot_at,pg_current_snapshot()::text AS snapshot').fetchone()
        bodies = conn.execute("""SELECT a.artifact_key,v.id,v.document->>'raw_path' AS path,v.raw_sha256 AS sha256
          FROM research_artifacts a JOIN artifact_versions v ON v.id=a.current_version
          WHERE a.artifact_key=ANY(%s) ORDER BY a.artifact_key""", (wanted,)).fetchall()
        for row in bodies:
            rows.append(dict(row, source_table='artifact_versions', scope='known_gim_current_body'))
        archives = conn.execute("""SELECT id,archive_path AS path,archive_sha256 AS sha256,archive_bytes AS expected_bytes
          FROM bulk_snapshot_assets WHERE id='cornell-arxiv-v310' AND state='verified'""").fetchall()
        for row in archives:
            rows.append(dict(row, source_table='bulk_snapshot_assets', scope='frozen_official_archive'))
        for table, order in (('harvest_pages', 'acquired_at'), ('submission_census_pages', 'created_at'),
                             ('source_history_pages', 'checked_at')):
            for row in conn.execute(f'SELECT id,raw_path AS path,raw_sha256 AS sha256 FROM {table} ORDER BY {order} DESC LIMIT %s', (limit,)).fetchall():
                rows.append(dict(row, source_table=table, scope='bounded_latest_source_pages'))
        for row in conn.execute("""SELECT id,artifact_path AS path,report_sha256 AS sha256
          FROM coverage_acceptance_reports WHERE artifact_status='written' ORDER BY created_at DESC LIMIT 1""").fetchall():
            rows.append(dict(row, source_table='coverage_acceptance_reports', scope='latest_written_outbox_report'))
    return rows, {'wanted_gim_keys': wanted, 'observed_gim_keys': [row['artifact_key'] for row in bodies],
                  'observed_verified_archives': len(archives), 'snapshot': snapshot}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--sample-limit', type=int, default=6)
    parser.add_argument('--max-hash-bytes', type=int, default=20_000_000)
    parser.add_argument('--hash-large-files', action='store_true')
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'data/acceptance')
    parser.add_argument('--resume', type=Path)
    parser.add_argument('--resume-sha256', help='Pinned SHA256 of the prior JSONL progress file')
    args = parser.parse_args()
    if not 1 <= args.sample_limit <= 25 or args.max_hash_bytes < 1:
        parser.error('sample-limit must be1..25 and max-hash-bytes must be positive')
    if bool(args.resume) != bool(args.resume_sha256):
        parser.error('--resume and --resume-sha256 must be supplied together')
    previous = {}
    if args.resume:
        source = stored_path(args.resume).resolve(strict=True)
        if source.stat().st_size > 16 * 1024 * 1024 or digest_file(source) != args.resume_sha256:
            parser.error('Prior progress file size/digest differs from the pinned resume reference')
        for line in source.read_text('utf-8').splitlines():
            item = json.loads(line)
            if item.get('event') == 'checked':
                entry = item['result']; previous[entry['fingerprint']] = entry
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env')
    rows, source_scope = collect(args.sample_limit)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    directory = stored_path(args.output_dir).resolve(); directory.mkdir(parents=True, exist_ok=True)
    journal = directory / ('server-storage-audit-' + stamp + '.jsonl')
    results = []
    with journal.open('x', encoding='utf-8') as output:
        for row in rows:
            value = inspect(row, maximum_hash_bytes=args.max_hash_bytes, hash_large_files=args.hash_large_files,
                            prior=previous.get(fingerprint(row)))
            results.append(value)
            output.write(json.dumps({'event': 'checked', 'result': value}, ensure_ascii=False, default=str) + '\n')
            output.flush(); os.fsync(output.fileno())
    known_complete = set(source_scope['wanted_gim_keys']) == set(source_scope['observed_gim_keys']) and source_scope['observed_verified_archives'] == 1
    report = {'checked_at': datetime.now(timezone.utc).isoformat(), 'source_scope': source_scope, 'samples': results,
              'all_required_known_sources_present': known_complete,
              'all_sampled_files_present': bool(results) and all(value['file_exists'] for value in results),
              'all_sampled_hashes_verified': bool(results) and all(value['hash_verified'] for value in results),
              'deferred_hashes': sum(value['hash_deferred'] for value in results),
              'errors': sum('error' in value for value in results),
              'checkpoint_reused': sum(value['reused_checkpoint'] for value in results),
              'progress_file': str(journal), 'progress_sha256': digest_file(journal),
              'resume_reference': str(args.resume) if args.resume else None,
              'production_rows_edited': False,
              'boundary': 'Bounded known-body/archive/outbox and recent-ledger samples only; not all database paths, all files, source coverage, or cloud deployment acceptance'}
    report['passed'] = known_complete and report['all_sampled_hashes_verified'] and not report['errors']
    target = journal.with_suffix('.json'); target.write_text(json.dumps(report, ensure_ascii=False, default=str, indent=2), 'utf-8')
    print(json.dumps({'passed': report['passed'], 'samples': len(results), 'errors': report['errors'],
                      'deferred_hashes': report['deferred_hashes'], 'receipt': str(target),
                      'progress_file': str(journal), 'progress_sha256': report['progress_sha256']}, ensure_ascii=False))
    raise SystemExit(0 if report['passed'] else 2)


if __name__ == '__main__':
    main()
