"""Read-only official API date-semantics check for a known multi-version paper."""
import json,sys,time
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import arxiv_monitor

scopes=[{'ids':['2607.08332']},
 {'ids':['2607.08332'],'categories':['cs.CL'],'start_date':'2026-07-09','end_date':'2026-07-09'},
 {'ids':['2607.08332'],'categories':['cs.CL'],'start_date':'2026-10-15','end_date':'2026-10-15'}]
report={'checked_at':datetime.now(timezone.utc).isoformat(),'known_official_abs_history':{
 'source_url':'https://arxiv.org/abs/2607.08332','v1':'2026-07-09T10:17:22Z','v3':'2026-10-15T08:12:52Z',
 'transport':'Official arXiv abstract history independently viewed through web tool'},'queries':[]}
for scope in scopes:
 entry={'scope':scope}
 for attempt in range(1,4):
  try:
   found=arxiv_monitor.discover(dict(scope,provider='arxiv_api',sort_by='submittedDate',sort_order='ascending'),limit=10)
   entry.update(status='success',result=found,attempt=attempt);break
  except Exception as exc:
   entry.update(status='source_error',code=getattr(exc,'code',type(exc).__name__),error=str(exc),attempt=attempt)
   if getattr(exc,'code',None)!='provider_busy' or attempt==3:break
   time.sleep(15)
 report['queries'].append(entry)
 print(json.dumps({'scope':scope,'status':entry['status'],'code':entry.get('code'),
   'source_total':entry.get('result',{}).get('coverage',{}).get('total_reported'),
   'metadata_dates':[{k:c['metadata'].get(k) for k in ('arxiv_id','first_submitted_at','version_at')}
    for c in entry.get('result',{}).get('candidates',[])]},ensure_ascii=False),flush=True)
target=ROOT/'data/acceptance'/('census-date-semantics-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
target.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
print(json.dumps({'record':str(target)},ensure_ascii=False),flush=True)
