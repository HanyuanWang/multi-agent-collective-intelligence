"""Immutable read-only live service snapshot with explicit coverage limits."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
from urllib.request import urlopen
import uuid

ROOT=Path(__file__).resolve().parents[1]
BASE='http://127.0.0.1:18790'


def get(path,timeout=15):
    started=time.monotonic()
    try:
        with urlopen(BASE+path,timeout=timeout) as response:
            raw=response.read()
            return {'url':BASE+path,'http_status':response.status,'body':json.loads(raw),
              'response_sha256':hashlib.sha256(raw).hexdigest(),'elapsed_seconds':round(time.monotonic()-started,3)}
    except Exception as exc:
        return {'url':BASE+path,'error':type(exc).__name__+': '+str(exc),
          'elapsed_seconds':round(time.monotonic()-started,3)}


def file_receipt(path):
    raw=path.read_bytes()
    return {'path':str(path),'sha256':hashlib.sha256(raw).hexdigest()}


def main():
    report={'checked_at':datetime.now(timezone.utc).isoformat(),'production_mutations':0,
      'target_start':'2024-11-03','target_end':'2026-11-02',
      'overall_systematic_AI_coverage_verified':False,
      'all_GIM_research_coverage_verified':False,
      'local_counts_are_source_denominators':False}
    report['health']=get('/api/health',10)
    if report['health'].get('body',{}).get('service')!='research-technology':
        target=ROOT/'data/acceptance'/('delivery-service-unavailable-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
        with target.open('x',encoding='utf-8') as stream:json.dump(report,stream,ensure_ascii=False,indent=2)
        print(json.dumps({'proof':file_receipt(target),'health':report['health'],'service_verified':False},ensure_ascii=False),flush=True)
        raise SystemExit(2)
    report['database_summary']=get('/api/database-summary')
    report['gim_research_results']=get('/api/research-results?q=GIM%20AI&start_date=2024-11-03&end_date=2026-11-02&limit=100')
    runtime_path=ROOT/'data/service/runtime.json';runtime_raw=runtime_path.read_bytes()
    report['runtime']=json.loads(runtime_raw)
    report['runtime_record']={'path':str(runtime_path),'sha256':hashlib.sha256(runtime_raw).hexdigest()}
    latest=sorted((ROOT/'data/acceptance').glob('census-progress-*.json'))[-1]
    report['census_progress_receipt']=file_receipt(latest)
    report['census_progress']=json.loads(latest.read_text('utf-8'))
    known={item.get('candidate_key') for item in report['gim_research_results'].get('body',{}).get('items',[])}
    report['gim_three_paper_keys_present']={'arxiv:2511.18850','arxiv:2607.08332','arxiv:2607.03935'}<=known
    report['limitations']=[
      'Official snapshot/category/window acquisition proof is separate from independent550-scope acceptance.',
      'Metadata candidates and relevance-pending records are not an all-AI denominator or a full cross-source deduplication proof.',
      'GIM known positives are three papers plus a preview, never a complete organization inventory claim.',
      'Fulltexts, literal excerpts and author-reported experiment values do not imply complete deep analysis or independent reproduction.',
      'Source-specific historical inventories, publication/model/data APIs and GitHub monitoring still have disclosed gaps.']
    raw=json.dumps(report,ensure_ascii=False,indent=2).encode('utf-8')
    target=ROOT/'data/acceptance'/('delivery-live-service-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
    with target.open('xb') as stream:stream.write(raw)
    summary=report['database_summary'].get('body',{})
    print(json.dumps({'proof':file_receipt(target),'health_http':report['health'].get('http_status'),
      'summary_http':report['database_summary'].get('http_status'),
      'summary_counts':{key:summary.get(key) for key in ('metadata_target_total','target_verified_dates',
        'target_dates_pending_verification','indexed_papers','pending_relevance','fulltext_papers','technical_analysis_complete')},
      'gim_http':report['gim_research_results'].get('http_status'),'gim_three_paper_keys_present':report['gim_three_paper_keys_present'],
      'current_policy_census_states':report['census_progress']['current_policy_states'],
      'current_policy_samples':sum(r['date_policy']=='utc-calendar-half-open-v2' and r['state']=='verified'
        for r in report['census_progress']['sample_policy_details'])},ensure_ascii=False),flush=True)


if __name__=='__main__':main()
