"""Advance only five evidenced post-reference monthly refreshes through native code.

No census generation, source ID set, raw page, or verification flag is edited.
The native worker performs its normal reconcile and next-generation acquisition.
"""
import argparse,hashlib,json,os,sys,uuid
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from psycopg.types.json import Jsonb
from rt_agent import acquisition,store
IDS=['e68ac29a773e41a8bd93b59df44c59dc','2290eefcbefd43e9a4921e41b5c791ef','a2d551004f5049a4a137a9d04453ad55','802fae45b36544d096bdd135b829a6bd','1190a700f87b4a4e80534d31de7ffb00']
def save(prefix,doc):
 raw=json.dumps(doc,ensure_ascii=False,sort_keys=True,indent=2,default=str).encode('utf-8')
 p=ROOT/'data/acceptance'/(prefix+'-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
 with p.open('xb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
 return {'path':str(p),'sha256':hashlib.sha256(raw).hexdigest()}
def main(apply=False):
 with store.connection() as c:
  if not apply:c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
  c.execute("SET LOCAL statement_timeout='20s'")
  scopes=c.execute('SELECT * FROM submission_census_scopes WHERE id=ANY(%s) ORDER BY id'+(' FOR UPDATE' if apply else ''),(IDS,)).fetchall()
  tasks=c.execute('SELECT * FROM pipeline_queue WHERE identity_key=ANY(%s) ORDER BY id'+(' FOR UPDATE' if apply else ''),(['submission-census:'+i for i in IDS],)).fetchall()
  pages=c.execute('SELECT * FROM submission_census_pages WHERE scope_id=ANY(%s) ORDER BY scope_id,generation,created_at',(IDS,)).fetchall()
  if len(scopes)!=5 or len(tasks)!=5:raise ValueError('Reviewed five scopes/tasks changed')
  raw_checks=[]
  for p in pages:
   path=Path(p['raw_path']).resolve()
   if not acquisition.allowed_raw_path(path):raise ValueError('Raw body outside retained source roots')
   if hashlib.sha256(path.read_bytes()).hexdigest()!=p['raw_sha256']:raise ValueError('Original source page differs')
   raw_checks.append({'id':p['id'],'generation':p['generation'],'raw_path':p['raw_path'],'raw_sha256':p['raw_sha256'],'hash_verified':True})
  by_scope={s['id']:s for s in scopes};selected=[];skipped=[]
  for t in tasks:
   s=by_scope[t['payload']['census_id']]
   valid=(str(s['start_date'])=='2026-11-01' and str(s['end_date'])=='2026-11-02' and s['generation']==2
      and s['state'] in ('gaps_found','reference_refresh_needed') and s['source_complete']
      and not s['error'] and not t['error'] and t['state'] in ('queued','retry_wait')
      and not s['missing_ids'] and not s['date_unverified_ids'] and not s['pending_normalization_ids'] and not s['scope_mismatch_ids'])
   (selected if valid else skipped).append({'task':t,'scope':s})
  doc={'checked_at':store.timestamp(),'dry_run':not apply,'scope_ids':IDS,'source_pages':raw_checks,
    'selected':[{'id':r['task']['id'],'scope_id':r['scope']['id'],'state':r['task']['state'],'scope_state':r['scope']['state'],'next_run_at':r['task']['next_run_at']} for r in selected],
    'skipped':[{'id':r['task']['id'],'scope_id':r['scope']['id'],'state':r['task']['state'],'scope_state':r['scope']['state'],'generation':r['scope']['generation'],'error':r['task']['error']} for r in skipped],
    'direct_reference_edits':0,'direct_verification_edits':0,'source_pages_modified':0}
  if apply and selected:
   doc['backup']=save('before-five-post-reference-refresh',{'scopes':scopes,'tasks':tasks,'all_original_source_pages':pages})
   for r in selected:
    t=r['task'];c.execute("UPDATE pipeline_queue SET next_run_at=now(),payload=payload||%s WHERE id=%s",(Jsonb({'priority':'user_requested','force':True}),t['id']))
    c.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'historical','post_reference_refresh_due_advanced',%s,%s)",(t['id'],t['state'],Jsonb({'backup':doc['backup'],'native_generation_refresh_required':True,'source_evidence_preserved':True})))
 proof=save('five-post-reference-refresh-'+('applied' if apply else 'dry-run'),doc)
 print(json.dumps({'receipt':proof,'selected':doc['selected'],'skipped':doc['skipped'],'source_pages_hash_verified':len(raw_checks)},ensure_ascii=False,default=str),flush=True)
if __name__=='__main__':
 if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
 p=argparse.ArgumentParser();p.add_argument('--apply',action='store_true');main(p.parse_args().apply)