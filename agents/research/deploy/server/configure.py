"""Generate a new server-only configuration; never reads existing credentials."""
import argparse
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets

PRESERVED_DATABASE_SETTINGS = {
    'timezone': 'Asia/Shanghai', 'datestyle': 'ISO, MDY', 'encoding': 'UTF8',
    'collation': 'C', 'ctype': 'C',
}


def configuration(hostname, email, runtime='/srv/research-runtime', database='/srv/research-postgres'):
    if (not re.fullmatch(r'(?=.{1,253}$)[a-z0-9]+(?:[a-z0-9.-]*[a-z0-9])?', hostname)
            or '.' not in hostname or '..' in hostname or hostname.endswith(('.test', '.invalid', '.localhost'))
            or hostname in ('example.com', 'example.org', 'example.net') or hostname.endswith('.example.com')):
        raise ValueError('Supply your actual fixed DNS hostname, without scheme/path/port')
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        raise ValueError('A public DNS hostname is required for automatic public certificates')
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email):
        raise ValueError('Supply a certificate contact email')
    for value in (runtime, database):
        if (not re.fullmatch(r'/srv/[A-Za-z0-9_/-]+', value) or value != str(PurePosixPath(value))
                or '..' in PurePosixPath(value).parts):
            raise ValueError('Use separate absolute /srv/ runtime and database paths')
    if runtime == database or runtime.startswith(database + '/') or database.startswith(runtime + '/'):
        raise ValueError('Runtime and PG cluster must be separate directories')
    path_map = {
        'D:/ResearchTechnologyIntelligenceAgent-runtime': '/srv/research-runtime',
        'D:/ResearchTechnologyIntelligenceData': '/srv/research-runtime/source-archives',
        'D:/YanXu/investment-agent/research-technology/data': '/srv/research-runtime/data',
        'C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data': '/srv/research-runtime/data',
    }
    # Container paths remain stable even when the host bind mount uses another /srv path.
    return {
        'RESEARCH_HOST': hostname, 'RESEARCH_EMAIL': email, 'RESEARCH_RELEASE': 'prepared-local',
        'RT_SERVER_RUNTIME': runtime, 'RT_SERVER_DATABASE': database,
        'RT_POSTGRES_PASSWORD': secrets.token_hex(32), 'RT_POSTGRES_IMAGE': 'postgres:18.6-bookworm',
        'RT_DATABASE_TIMEZONE': PRESERVED_DATABASE_SETTINGS['timezone'],
        'RT_DATABASE_DATESTYLE': PRESERVED_DATABASE_SETTINGS['datestyle'],
        'RT_DATABASE_ENCODING': PRESERVED_DATABASE_SETTINGS['encoding'],
        'RT_DATABASE_LOCALE': PRESERVED_DATABASE_SETTINGS['collation'],
        'RT_VIEWER_SUBNET': '172.29.90.0/28', 'RT_CADDY_PROXY_IP': '172.29.90.2',
        'RT_GATEWAY_IP': '172.29.90.3', 'RT_STORED_PATH_MAP': json.dumps(path_map, ensure_ascii=False, separators=(',', ':')),
        'RT_GITHUB_TOKEN': '', 'RT_ANALYSIS_URL': '', 'RT_ANALYSIS_MODEL': '', 'RT_ANALYSIS_API_KEY': '',
    }


def write_new(path, values):
    for key, value in values.items():
        if not re.fullmatch('[A-Z][A-Z0-9_]*', key) or any(c in value for c in "\n\r'"):
            raise ValueError('Invalid environment key/value')
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as target:
        for key, value in values.items():
            target.write(key + "='" + value + "'\n")
    return path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--hostname', required=True)
    parser.add_argument('--email', required=True)
    parser.add_argument('--runtime', default='/srv/research-runtime')
    parser.add_argument('--database', default='/srv/research-postgres')
    parser.add_argument('--output', type=Path, default=Path(__file__).with_name('.env'))
    args = parser.parse_args()
    values = configuration(args.hostname, args.email, args.runtime, args.database)
    path = write_new(args.output, values)
    print(json.dumps({'configuration': str(path), 'hostname': args.hostname,
                      'password_printed': False, 'existing_configuration_replaced': False}))


if __name__ == '__main__':
    main()
