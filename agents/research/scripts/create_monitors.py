"""Idempotently register daily, entry-only checks for owned P0 AND P1 sources."""
import json
import urllib.request

BASE = 'http://127.0.0.1:18790'


def api(path, body=None):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body else None,
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=20) as response:
        return json.load(response)


def main():
    assert api('/api/health').get('service') == 'research-technology'
    existing = {j['scope'].get('source_id') for j in api('/api/jobs')['items']
                if j['mode'] == 'continuous' and j['status'] != 'cancelled' and j['scope'].get('entry_only')}
    sources = sorted(api('/api/sources')['items'], key=lambda s: s['priority'])
    created = []
    for source in sources:
        if source['owner_agent'] != 'research-technology' or source['source_id'] in existing:
            continue
        job = api('/api/jobs', {'mode': 'continuous', 'scope': {'provider': 'official',
                  'url': source['original_url'], 'source_id': source['source_id'], 'entry_only': True},
                  'budget': {'max_items': 1, 'max_seconds': 120}, 'interval_seconds': 86400})
        created.append({'job_id': job['id'], 'source_id': source['source_id'], 'priority': source['priority']})
    print(json.dumps({'created': created, 'existing_count': len(existing)}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
