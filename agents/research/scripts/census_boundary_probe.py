"""Preserve official date evidence for the five outstanding month-boundary IDs.

This probe never changes source references, candidates, dates or queue tasks.
"""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from rt_agent import arxiv_monitor, store

IDS = ['2412.00619', '2507.01067', '2611.01361', '2606.01504', '2604.00327']


def main():
    report = {'checked_at': datetime.now(timezone.utc).isoformat(), 'read_only': True,
      'ids': IDS, 'population_or_date_claim_changed': False}
    with store.connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        conn.execute("SET LOCAL statement_timeout='10s'")
        report['local_records'] = conn.execute('''SELECT c.id,c.candidate_key,c.title,c.metadata,
          s.first_submitted_at,s.latest_version_at,s.index_date,s.submission_date_status,s.submission_date_evidence,
          s.target_membership FROM research_candidates c JOIN paper_index_state s ON s.candidate_id=c.id
          WHERE c.candidate_key=ANY(%s) ORDER BY c.candidate_key''', (['arxiv:' + identifier for identifier in IDS],)).fetchall()
    try:
        report['official_api_response'] = arxiv_monitor.discover({'provider': 'arxiv_api', 'ids': IDS}, limit=100)
    except Exception as exc:
        report['official_api_error'] = {'code': getattr(exc, 'code', type(exc).__name__), 'message': str(exc)[:600]}
    report['boundary_queries'] = []
    for upper in ('202411302359', '202412010000', 'half_open_202412010000'):
        date_query = ('(submittedDate:[202411300000 TO 202412010000] ANDNOT '
          'submittedDate:[202412010000 TO 202412010000])') if upper.startswith('half_open_') else 'submittedDate:[202411300000 TO ' + upper + ']'
        query = {'provider': 'arxiv_api', 'ids': ['2412.00619'],
          'query': date_query}
        evidence = {'scope': query}
        for attempt in range(1, 11):
            try:
                evidence['result'] = arxiv_monitor.discover(query, limit=10)
                evidence.pop('error', None)
                break
            except Exception as exc:
                evidence['error'] = {'code': getattr(exc, 'code', type(exc).__name__), 'message': str(exc)[:600]}
                if getattr(exc, 'code', None) != 'provider_busy' or attempt == 10:
                    break
                print(json.dumps({'retry': attempt, 'source': 'arxiv', 'reason': 'shared_provider_busy'}), flush=True)
                time.sleep(4)
        report['boundary_queries'].append(evidence)
    raw = json.dumps(report, ensure_ascii=False, indent=2, default=str).encode('utf-8')
    target = ROOT / 'data/acceptance' / ('census-boundary-probe-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + uuid.uuid4().hex[:8] + '.json')
    with target.open('xb') as stream:
        stream.write(raw)
    result = report.get('official_api_response', {})
    print(json.dumps({'path': str(target), 'sha256': hashlib.sha256(raw).hexdigest(),
      'source_error': report.get('official_api_error'),
      'boundary_queries': [{'scope': item['scope'], 'source_total': item.get('result', {}).get('coverage', {}).get('total_reported'),
        'ids': [c['metadata'].get('arxiv_id') for c in item.get('result', {}).get('candidates', [])], 'error': item.get('error')}
        for item in report['boundary_queries']],
      'local_dates': [{k: row[k] for k in ('candidate_key','first_submitted_at','submission_date_status')} for row in report['local_records']],
      'source_dates': [{k: c['metadata'].get(k) for k in ('arxiv_id','first_submitted_at','version_at')} for c in result.get('candidates', [])]}, ensure_ascii=False, default=str))


if __name__ == '__main__':
    main()
