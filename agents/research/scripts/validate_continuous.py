"""Request genuine second polls. Never invent an upstream change."""
import json
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = 'http://127.0.0.1:18790/api'


def api(path, post=False):
    request = urllib.request.Request(BASE + path, data=b'{}' if post else None,
                                     headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def main():
    assert api('/health')['service'] == 'research-technology'
    monitors = api('/monitors')['items']
    selected = []
    for predicate in [
        lambda m: m['provider']=='github_repository' and m['config'].get('url')=='https://github.com/duanyytop/agents-radar',
        lambda m: m['provider']=='arxiv_api' and m['config'].get('categories')==['cs.NE'],
        lambda m: m['provider']=='arxiv_api' and m.get('source_id') and m.get('last_success_at'),
        lambda m: m['provider']=='official_publications' and m.get('source_id') and m.get('last_success_at'),
    ]:
        item = next((m for m in monitors if predicate(m) and m.get('last_success_at')), None)
        if item:
            response = api('/monitors/' + item['id'] + '/check', True)
            selected.append({'monitor_id': item['id'], 'name': item['name'], 'job_id': response['active_job_id']})
    print(json.dumps({'second_checks': selected}, ensure_ascii=False), flush=True)
    until = time.monotonic() + 50
    jobs = []
    while time.monotonic() < until:
        jobs = [api('/jobs/' + row['job_id']) for row in selected]
        print([(row['id'],row['status'],row['stage']) for row in jobs], flush=True)
        if all(row['status'] in ('completed','retry_wait','failed','paused') for row in jobs):
            break
        time.sleep(5)
    report = {'captured_at': datetime.now(timezone.utc).isoformat(), 'requests': selected, 'jobs': jobs,
              'note': 'Actual repeated reads; unchanged external content must not generate fabricated change events'}
    destination = ROOT / 'data/acceptance' / ('continuous-poll-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    with destination.open('x', encoding='utf-8') as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    print('record', str(destination), flush=True)


if __name__ == '__main__':
    main()
