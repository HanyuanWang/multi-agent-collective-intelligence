"""Read deployed quality APIs and real JSON downloads; no production mutations."""
import argparse
import hashlib
import json
import sys
from time import perf_counter
from datetime import datetime,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import httpx

parser=argparse.ArgumentParser();parser.add_argument('output',type=Path);args=parser.parse_args()
folder=args.output.resolve();folder.mkdir(parents=True,exist_ok=True)
results=[];deliveries={}
with httpx.Client(base_url='http://127.0.0.1:18780',trust_env=False,timeout=60,headers={'X-Local-Request':'1'}) as client:
    def read(path):
        started=perf_counter();response=client.get(path);response.raise_for_status();value=response.json()
        results.append({'path':path,'status':response.status_code,'bytes':len(response.content),
            'elapsed_seconds':round(perf_counter()-started,3),
            'sha256':hashlib.sha256(response.content).hexdigest(),'total':value.get('total'),
            'cutoff_at':value.get('cutoff_at')})
        return value,response.content
    overview,_=read('/api/quality/overview')
    if not overview.get('ready') or not overview.get('run'):
        raise RuntimeError('Real quality migration and persisted run must exist before acceptance')
    if not sum(overview.get('claim_states',{}).values()):
        raise RuntimeError('Persisted field claims do not exist; cannot accept an empty demo')
    entities,_=read('/api/quality/entities?limit=50')
    if entities['items']:read('/api/quality/entities/'+entities['items'][0]['id'])
    trusted,_=read('/api/quality/funding?status=VERIFIED&limit=50')
    if any(item['status']!='VERIFIED' for item in trusted['items']):raise RuntimeError('Raw candidate mixed into trusted funding')
    candidates,_=read('/api/quality/funding?status=RAW&limit=50')
    if any(item['status']=='VERIFIED' for item in candidates['items']):raise RuntimeError('Trusted funding mixed into raw-only partition')
    for name in ('accounts','months','reviews','corrections','runs'):read('/api/quality/'+name+'?limit=50')
    for name in ('diagnosis','entities','funding','accounts','months','frozen_months','corrections','reviews'):
        result,body=read('/api/quality/export/'+name+'.json')
        if name!='diagnosis' and (len(result['items'])!=result['total'] or result.get('limit')):
            raise RuntimeError('Downloaded audit delivery was silently paginated: '+name)
        deliveries[name]=result
        (folder/('ui-download-'+name+'.json')).write_bytes(body)
    requested=deliveries['months'];frozen=deliveries['frozen_months']
    start=datetime.fromisoformat(requested['run']['window_start'])
    end=datetime.fromisoformat(requested['run'].get('latest_window_end') or requested['run']['window_end'])
    if any(datetime.fromisoformat(row['range_start'])<start or datetime.fromisoformat(row['range_end'])>end for row in requested['items']):
        raise RuntimeError('Requested month delivery includes rows outside the current request window')
    if requested['items'] and max(datetime.fromisoformat(row['range_end']) for row in requested['items'])!=end:
        raise RuntimeError('Requested month delivery omits the latest incremental interval')
    month_windows={'requested':requested['total'],'frozen':frozen['total'],'start':start.isoformat(),'end':end.isoformat()}
report={'observed_at':datetime.now(timezone.utc).isoformat(),'pass':True,'real_run_id':overview['run']['id'],
        'read_only':True,'external_requests':0,'checks':results,'raw_and_verified_funding_separated':True,'month_windows':month_windows}
(folder/'quality-api-smoke.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'pass':True,'run_id':overview['run']['id'],'requests':len(results),'get_only':True,
                  'downloaded_json_deliveries':8},ensure_ascii=False))
