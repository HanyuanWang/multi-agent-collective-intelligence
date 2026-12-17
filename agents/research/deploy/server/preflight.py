"""Read-only Linux/Docker preflight; never provisions a server or changes DNS."""
import argparse
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys


def check_values(values):
    from configure import configuration, PRESERVED_DATABASE_SETTINGS
    configuration(values.get('RESEARCH_HOST', ''), values.get('RESEARCH_EMAIL', ''),
                  values.get('RT_SERVER_RUNTIME', ''), values.get('RT_SERVER_DATABASE', ''))
    if not re.fullmatch(r'[a-f0-9]{64}', values.get('RT_POSTGRES_PASSWORD', '')):
        raise ValueError('Generate a dedicated URI-safe 64-hex database password')
    for name, key in (('RT_DATABASE_TIMEZONE', 'timezone'), ('RT_DATABASE_DATESTYLE', 'datestyle'),
                      ('RT_DATABASE_ENCODING', 'encoding'), ('RT_DATABASE_LOCALE', 'collation')):
        if values.get(name) != PRESERVED_DATABASE_SETTINGS[key]:
            raise ValueError('Preserve the reviewed source database setting: ' + name)
    subnet = ipaddress.ip_network(values.get('RT_VIEWER_SUBNET', '172.29.90.0/28'))
    caddy = ipaddress.ip_address(values.get('RT_CADDY_PROXY_IP', '172.29.90.2'))
    gateway = ipaddress.ip_address(values.get('RT_GATEWAY_IP', '172.29.90.3'))
    if (subnet.version != 4 or not subnet.is_private or caddy not in subnet or gateway not in subnet or caddy == gateway
            or caddy in (subnet.network_address, subnet.broadcast_address)
            or gateway in (subnet.network_address, subnet.broadcast_address)):
        raise ValueError('The two distinct reverse-proxy addresses must be inside the private viewer network')
    mapping = json.loads(values.get('RT_STORED_PATH_MAP', '{}'))
    if not isinstance(mapping, dict) or not mapping:
        raise ValueError('An explicit preserved-path map is required for the existing database')
    for source, target in mapping.items():
        base = '/srv/research-runtime'
        if (not isinstance(source, str) or not isinstance(target, str)
                or not (target == base or target.startswith(base + '/'))
                or '..' in PurePosixPath(target).parts or '\\' in target):
            raise ValueError('Legacy path mappings may target only the shared runtime mount')
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--env-file', type=Path, default=Path(__file__).with_name('.env'))
    parser.add_argument('--minimum-free-gib', type=int, default=80,
                        help='Initial import needs data + database + retained dump + working headroom')
    args = parser.parse_args()
    sys.path[:0] = [str(Path(__file__).resolve().parents[2])]
    from dotenv import dotenv_values
    values = {k: v or '' for k, v in dotenv_values(args.env_file).items()}
    check_values(values)
    report = {'checks': [], 'provisioned': False, 'secrets_printed': False}
    report['checks'].append({'name': 'configuration', 'passed': True})
    report['checks'].append({'name': 'Linux target', 'passed': sys.platform.startswith('linux')})
    docker = shutil.which('docker')
    report['checks'].append({'name': 'Docker executable', 'passed': bool(docker)})
    if docker:
        version = subprocess.run([docker, 'compose', 'version', '--short'], capture_output=True, text=True)
        # Do not run `compose config`: its rendered output contains actual environment secrets.
        report['checks'].append({'name': 'Docker Compose', 'passed': version.returncode == 0,
                                 'version': version.stdout.strip() if version.returncode == 0 else None})
        config = subprocess.run([docker, 'compose', '--env-file', str(args.env_file.resolve()),
            '-f', str(Path(__file__).with_name('compose.yaml')), 'config', '--quiet'], capture_output=True)
        report['checks'].append({'name': 'Compose validation', 'passed': config.returncode == 0})
    if sys.platform.startswith('linux'):
        current = args.env_file.stat()
        report['checks'].append({'name': 'private environment file', 'passed': current.st_mode & 0o077 == 0})
        runtime = Path(values['RT_SERVER_RUNTIME'])
        ancestor = runtime
        while not ancestor.exists() and ancestor != ancestor.parent:
            ancestor = ancestor.parent
        free = shutil.disk_usage(ancestor).free
        report['checks'].append({'name': 'import disk headroom', 'passed': free >= args.minimum_free_gib * 1024**3,
                                 'free_bytes': free, 'required_gib': args.minimum_free_gib})
        report['checks'].append({'name': 'runtime initialized for UID10001',
            'passed': runtime.is_dir() and runtime.stat().st_uid == 10001})
    report['passed'] = all(check['passed'] for check in report['checks'])
    print(json.dumps(report, ensure_ascii=False))
    raise SystemExit(0 if report['passed'] else 1)


if __name__ == '__main__':
    main()
