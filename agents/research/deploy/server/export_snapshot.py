"""Explicit full research migration export, not run during preparation.

The PostgreSQL dump and counts use one exported MVCC snapshot. Immutable asset
bytes retain SHA256 and Windows path strings in the database stay unchanged.
No process or queue is stopped by this tool. Final cutover requires the caller
to stop only the authorized research writers first.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(ROOT)]
from snapshot_io import archive_assets, digest_file


def connection_environment(dsn):
    from psycopg.conninfo import conninfo_to_dict
    parsed = conninfo_to_dict(dsn)
    if parsed.get('dbname') != 'research_technology':
        raise ValueError('Export only the independent research_technology database')
    env = dict(os.environ)
    for key, variable in (('host', 'PGHOST'), ('port', 'PGPORT'), ('user', 'PGUSER'),
                          ('password', 'PGPASSWORD'), ('dbname', 'PGDATABASE')):
        if parsed.get(key):
            env[variable] = parsed[key]
    env['PGAPPNAME'] = 'research-server-migration-dump'
    return env


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--runtime', type=Path, default=Path('D:/ResearchTechnologyIntelligenceAgent-runtime'))
    parser.add_argument('--pg-dump', type=Path, required=True)
    parser.add_argument('--target-id', required=True, help='Reviewed server inventory ID or fixed hostname')
    parser.add_argument('--output', type=Path, required=True, help='A new export directory; never an existing archive')
    parser.add_argument('--final', action='store_true', help='Refuse a final export while research clients remain connected')
    parser.add_argument('--apply', action='store_true', help='Actually create the large dump and asset archive')
    args = parser.parse_args()
    pg_dump = args.pg_dump.resolve(strict=True)
    runtime = args.runtime.resolve(strict=True)
    output = args.output.resolve()
    if output.exists() or output == runtime or output.is_relative_to(runtime / 'data') or output.is_relative_to(runtime / 'source-archives'):
        raise ValueError('Use a new export directory outside the captured source directories')
    if len(args.target_id) > 253 or any(c in args.target_id for c in '\n\r\0'):
        raise ValueError('Invalid reviewed target ID')
    report = {'created_at': datetime.now(timezone.utc).isoformat(), 'target_id': args.target_id,
              'dry_run': not args.apply, 'final_requested': args.final, 'public_schema_only': True,
              'synthetic_schemas_left_on_source': True, 'source_business_rows_changed': False,
              'source_processes_stopped': False, 'cloud_site_verified': False,
              'source_runtime': str(runtime), 'output': str(output)}
    if not args.apply:
        print(json.dumps(report))
        return
    from dotenv import dotenv_values
    import psycopg
    from psycopg import sql
    dsn = os.environ.get('RT_DATABASE_URL') or dotenv_values(ROOT / '.env').get('RT_DATABASE_URL')
    env = connection_environment(dsn or '')
    output.mkdir(parents=True, mode=0o700)
    dump_path = output / 'research-public.dump'
    try:
        with psycopg.connect(dsn, application_name='research-server-migration-export', connect_timeout=10) as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            conn.execute("SET LOCAL statement_timeout='60s'")
            writers = conn.execute("""SELECT application_name,state FROM pg_stat_activity
              WHERE datname=current_database() AND application_name LIKE 'research-technology:%'""").fetchall()
            report['research_connections'] = [{'application_name': r[0], 'state': r[1]} for r in writers]
            if args.final and writers:
                raise RuntimeError('Research clients are still connected; final export refused without changing them')
            report['source_server_version'] = conn.execute('SHOW server_version').fetchone()[0]
            if not report['source_server_version'].startswith('18.'):
                raise RuntimeError('Prepare and verify a compatible PostgreSQL 18 migration first')
            locale = conn.execute('SELECT datcollate,datctype FROM pg_database WHERE datname=current_database()').fetchone()
            report['source_database_settings'] = {
                'timezone': conn.execute('SHOW TimeZone').fetchone()[0],
                'datestyle': conn.execute('SHOW DateStyle').fetchone()[0],
                'encoding': conn.execute('SHOW server_encoding').fetchone()[0],
                'collation': locale[0], 'ctype': locale[1],
            }
            from configure import PRESERVED_DATABASE_SETTINGS
            if report['source_database_settings'] != PRESERVED_DATABASE_SETTINGS:
                raise RuntimeError('Source DB calendar/locale changed; review server configuration before migration')
            snapshot = conn.execute('SELECT pg_export_snapshot()').fetchone()[0]
            report['database_snapshot'] = snapshot
            command = [str(pg_dump), '--format=custom', '--compress=6', '--no-owner', '--no-acl',
                       '--schema=public', '--snapshot=' + snapshot, '--file=' + str(dump_path)]
            completed = subprocess.run(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            if completed.returncode:
                raise RuntimeError('pg_dump failed; partial output retained, no source data changed')
            tables = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename").fetchall()
            report['table_counts'] = {name: conn.execute(sql.SQL('SELECT count(*) FROM public.{}').format(sql.Identifier(name))).fetchone()[0]
                                      for (name,) in tables}
        report['dump'] = {'name': dump_path.name, 'bytes': dump_path.stat().st_size, 'sha256': digest_file(dump_path)}
        archive = output / 'research-assets.tar'
        report['assets'] = archive_assets(runtime, archive)
        report['asset_archive'] = {'name': archive.name, 'bytes': archive.stat().st_size, 'sha256': digest_file(archive)}
        report['consistent_export'] = not report['assets']['changed_during_export']
        report['final_export_candidate'] = bool(args.final and report['consistent_export'])
        if not report['consistent_export']:
            raise RuntimeError('Assets changed while exporting; retain the seed but do not use it as final cutover')
        report['passed'] = True
    except Exception as error:
        report['passed'] = False
        report['error'] = {'type': type(error).__name__, 'message': str(error)[:300]}
        raise
    finally:
        (output / 'manifest.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf-8')
        print(json.dumps({'manifest': str(output / 'manifest.json'), 'passed': report.get('passed', False),
                          'secrets_printed': False, 'cloud_site_verified': False}))


if __name__ == '__main__':
    main()
