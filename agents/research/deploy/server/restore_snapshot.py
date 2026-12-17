"""Verify transfers and restore only to an empty dedicated Docker PG schema.

No `--clean`, no DROP, no overwrite of different assets, no local-service stops.
Both source database/data and unsuccessful destination imports are retained.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import uuid

from snapshot_io import digest_file, restore_assets


def toc_has_trigram_extension(toc):
    return any(re.search(r'^\d+;\s+\d+\s+\d+\s+EXTENSION\s+-\s+pg_trgm(?:\s|$)', line)
               for line in toc.splitlines())


def skip_existing_public_schema(toc):
    """Comment only the existing public namespace's CREATE entry, keep all else."""
    omitted, lines = [], []
    pattern = re.compile(r'^\d+;\s+\d+\s+\d+\s+SCHEMA\s+-\s+public(?:\s|$)')
    for line in toc.splitlines(keepends=True):
        if pattern.match(line):
            omitted.append(line.rstrip('\r\n'))
            lines.append('; EXISTING PUBLIC NAMESPACE ONLY: ' + line)
        else:
            lines.append(line)
    if len(omitted) > 1:
        raise ValueError('Unexpected multiple public schema definitions; review archive')
    return ''.join(lines), omitted


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--env-file', type=Path, default=Path(__file__).with_name('.env'))
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    from dotenv import dotenv_values
    from preflight import check_values
    values = {k: v or '' for k, v in dotenv_values(args.env_file).items()}
    check_values(values)
    manifest = json.loads(args.manifest.read_text('utf-8'))
    if not manifest.get('passed') or not manifest.get('consistent_export'):
        raise ValueError('Require a successfully verified source export')
    source = args.manifest.parent.resolve()
    paths = {}
    for field in ('dump', 'asset_archive'):
        entry = manifest[field]
        name = entry['name']
        if Path(name).name != name:
            raise ValueError('Transferred artifact must be beside its manifest')
        path = (source / name).resolve(strict=True)
        if path.parent != source or path.stat().st_size != entry['bytes'] or digest_file(path) != entry['sha256']:
            raise ValueError('Transferred file differs from source SHA256 manifest')
        paths[field] = path
    command = ['docker', 'compose', '--env-file', str(args.env_file.resolve()), '-f', str(Path(__file__).with_name('compose.yaml'))]
    def run(arguments, stdin=None):
        result = subprocess.run(command + ['exec', '-T', 'database'] + arguments,
                                stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if result.returncode:
            raise RuntimeError('Dedicated database operation failed; partial destination retained')
        return result.stdout.decode('utf-8')
    def query(statement):
        return run(['psql', '-X', '-A', '-t', '-v', 'ON_ERROR_STOP=1', '-U', 'research_technology', '-d', 'research_technology', '-c', statement]).strip()
    report = {'created_at': datetime.now(timezone.utc).isoformat(), 'dry_run': not args.apply,
              'transfer_sha256_verified': True, 'source_changed': False, 'cloud_site_verified': False,
              'workers_started': False, 'source_manifest': str(args.manifest.resolve())}
    if not args.apply:
        print(json.dumps(report))
        return
    services = subprocess.run(command + ['ps', '--services', '--status', 'running'], capture_output=True, text=True)
    if services.returncode or set(services.stdout.split()) != {'database'}:
        raise RuntimeError('Start only the dedicated database; API/workers/public site must stay stopped during restore')
    if not query('SHOW server_version').startswith('18.'):
        raise RuntimeError('Destination PG major must match verified PostgreSQL 18')
    if query("SELECT count(*) FROM pg_tables WHERE schemaname='public'") != '0':
        raise RuntimeError('Destination public schema has tables; preserved without DROP/clean')
    if query("SELECT EXISTS(SELECT 1 FROM pg_namespace WHERE nspname='public')") != 't':
        raise RuntimeError('Use a fresh official PG database with its default public namespace')
    from configure import PRESERVED_DATABASE_SETTINGS
    locale = json.loads(query("SELECT json_build_object('collation',datcollate,'ctype',datctype) FROM pg_database WHERE datname=current_database()"))
    target_settings = dict(locale, timezone=query('SHOW TimeZone'), datestyle=query('SHOW DateStyle'), encoding=query('SHOW server_encoding'))
    if (manifest.get('source_database_settings') != PRESERVED_DATABASE_SETTINGS
            or target_settings != manifest['source_database_settings']):
        raise RuntimeError('Source/target database calendar or locale differs; no schema/data restored')
    report['preserved_database_settings'] = target_settings
    with paths['dump'].open('rb') as source_dump:
        toc = run(['pg_restore', '--list'], source_dump)
    restore_toc, omitted = skip_existing_public_schema(toc)
    token = uuid.uuid4().hex
    toc_host = source / ('restore-use-list-' + token + '.toc')
    descriptor = os.open(toc_host, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as target_toc:
        target_toc.write(restore_toc)
    container = subprocess.run(command + ['ps', '--quiet', 'database'], capture_output=True, text=True)
    container_id = container.stdout.strip()
    if container.returncode or not re.fullmatch('[a-f0-9]{12,64}', container_id):
        raise RuntimeError('Cannot identify this compose database container; preserved TOC')
    toc_container = '/tmp/research-package-restore-' + token + '.toc'
    copied = subprocess.run(['docker', 'cp', str(toc_host), container_id + ':' + toc_container],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if copied.returncode:
        raise RuntimeError('Cannot transfer controlled restore list; no schema/data restored')
    report['restore_use_list'] = {'host_path': str(toc_host), 'container_path': toc_container,
        'sha256': digest_file(toc_host), 'omitted_existing_public_schema_entries': omitted,
        'all_other_toc_lines_preserved': True}
    if not toc_has_trigram_extension(toc):
        query('CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public')
        report['pg_trgm_created_before_schema_restore'] = True
    report['assets'] = restore_assets(paths['asset_archive'], manifest['assets']['files'], Path(values['RT_SERVER_RUNTIME']))
    with paths['dump'].open('rb') as source_dump:
        run(['pg_restore', '--exit-on-error', '--no-owner', '--no-acl', '--use-list=' + toc_container,
             '-U', 'research_technology', '-d', 'research_technology'], source_dump)
    report['counts'] = {}
    for table, expected in manifest['table_counts'].items():
        if not re.fullmatch(r'[a-z_][a-z_0-9]*', table):
            raise ValueError('Unexpected manifest table identifier')
        actual = int(query('SELECT count(*) FROM public."' + table + '"'))
        report['counts'][table] = {'source': expected, 'target': actual, 'passed': expected == actual}
    report['passed'] = all(value['passed'] for value in report['counts'].values())
    report['final_export_candidate'] = manifest['final_export_candidate']
    target = source / ('restore-receipt-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf-8')
    print(json.dumps({'passed': report['passed'], 'receipt': str(target), 'cloud_site_verified': False}))
    raise SystemExit(0 if report['passed'] else 1)


if __name__ == '__main__':
    main()
