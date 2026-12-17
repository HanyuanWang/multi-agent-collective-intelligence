"""Submit genuine read-only public research; retain each run append-only."""
import argparse
import json
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE = 'http://127.0.0.1:18790'
ROOT = Path(__file__).resolve().parents[1]


def request(path, body=None):
    raw = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=raw, headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=20) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seconds', type=int, default=45)
    parser.add_argument('--job', action='append')
    args = parser.parse_args()
    health = request('/api/health')
    assert health.get('service') == 'research-technology', 'Wrong service; no tasks submitted'
    jobs = args.job or []
    if not jobs:
        # Exact original-paper link, bounded real keyword search, actual code, official page.
        scopes = [
            {'provider': 'arxiv', 'url': 'https://arxiv.org/abs/1706.03762v7'},
            {'provider': 'arxiv', 'query': 'ti:"Attention Is All You Need"'},
            {'provider': 'github', 'query': 'repo:karpathy/nanoGPT'},
            {'provider': 'official', 'url': 'https://hai.stanford.edu/research'},
        ]
        for scope in scopes:
            job = request('/api/jobs', {'mode': 'on_demand', 'scope': scope,
                                       'budget': {'max_items': 1, 'max_seconds': 180}})
            jobs.append(job['id'])
            print('submitted', job['id'], scope, flush=True)
    until = time.monotonic() + min(55, args.seconds)
    while time.monotonic() < until:
        states = [request('/api/jobs/' + jid) for jid in jobs]
        print([(j['id'], j['status'], j['stage']) for j in states], flush=True)
        if all(j['status'] not in ('queued', 'running') for j in states):
            break
        time.sleep(5)
    states = [request('/api/jobs/' + jid) for jid in jobs]
    artifacts = request('/api/artifacts')['items']
    results = []
    for artifact in artifacts:
        detail = request('/api/artifacts/' + artifact['id'])
        results.append({k: detail.get(k) for k in ('id', 'title', 'source_url', 'kind', 'version', 'coverage', 'content_status', 'analysis_status', 'gaps', 'versions', 'relations')})
        results[-1]['evidence_ids'] = [f['evidence_id'] for f in detail['findings']]
        results[-1]['findings_count'] = len(detail['findings'])
        results[-1]['experiment_count'] = len(detail['experiments'])
    report = {'run_at': datetime.now(timezone.utc).isoformat(), 'service': health,
              'jobs': states, 'artifacts': results, 'overview': request('/api/overview'),
              'coverage': request('/api/coverage'),
              'scope_note': '真实公开样本验证；非全白名单覆盖，非深度模型研究或独立复现'}
    destination = ROOT / 'data/acceptance' / ('e2e-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    with destination.open('x', encoding='utf-8') as target:
        json.dump(report, target, ensure_ascii=False, indent=2)
    print('report', str(destination), flush=True)


if __name__ == '__main__':
    main()
