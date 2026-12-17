"""Back up and request new native generations for five affected predeclared days."""
import hashlib,json,os,sys,uuid
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from psycopg.types.json import Jsonb
from rt_agent import acquisition,store
CATS=['cs.AI','cs.LG','cs.MA','q-bio.BM','q-bio.NC'];CID='1103c7c657794d1688b84dec346aac0c'
def save(prefix,doc):
 raw=json.dumps(doc,ensure_ascii=False,sort_keys=True,indent=2,default=str).encode('utf-8');p=ROOT/'data/acceptance'/(prefix+'-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
 with p.open('xb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
 return {'path':str(p),'sha256':hashlib.sha256(raw).hexdigest()}
def main():
 with store.connection() as c:
  c.execute("SET LOCAL statement_timeout='15s'")
  audits=c.execute("SELECT * FROM coverage_audits WHERE campaign_id=%s AND category=ANY(%s) AND sample_start='2026-11-02' AND sample_end='2026-11-02' ORDER BY id FOR UPDATE",(CID,CATS)).fetchall()
  assert len(audits)==5
  tasks=c.execute('SELECT * FROM pipeline_queue WHERE identity_key=ANY(%s) ORDER BY id FOR UPDATE',(['audit:'+a['id'] for a in audits],)).fetchall();assert len(tasks)==5
  raw_checks=[]
  for a in audits:
   for e in a['source_evidence']:
    info=e['coverage'];path=Path(info['raw_path']).resolve();valid=acquisition.allowed_raw_path(path) and path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==info['raw_sha256']
    if not valid:raise ValueError('Original audited source body missing or corrupt')
    raw_checks.append({'audit_id':a['id'],'reference_generation':e.get('reference_generation',1),'raw_path':str(path),'raw_sha256':info['raw_sha256'],'hash_verified':True})
  backup=save('before-five-final-day-audit-refresh',{'audits':audits,'tasks':tasks,'original_raw_bodies':raw_checks})
  selected=[];skipped=[]
  by_id={t['payload']['audit_id']:t for t in tasks}
  for a in audits:
   t=by_id[a['id']]
   if t['state']!='completed' or a['state']!='verified':
    skipped.append({'audit_id':a['id'],'task_id':t['id'],'audit_state':a['state'],'queue_state':t['state']});continue
   generation=int(a['source_evidence'][-1].get('reference_generation',1))+1
   c.execute("UPDATE pipeline_queue SET state='queued',cursor='{}',payload=payload||%s,error=NULL,next_run_at=now(),completed_at=NULL WHERE id=%s",(Jsonb({'reference_generation':generation,'priority':'user_requested','force':True}),t['id']))
   error={'code':'new_native_audit_reference_requested','reason':'Late strongly dated records were observed after the previous final-day reference','reference_generation':generation,'backup':backup}
   c.execute("UPDATE coverage_audits SET state='refresh_queued',error=%s WHERE id=%s",(Jsonb(error),a['id']))
   c.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'linking','predeclared_final_day_refresh_queued','queued',%s)",(t['id'],Jsonb(error)))
   selected.append({'audit_id':a['id'],'category':a['category'],'task_id':t['id'],'reference_generation':generation})
 receipt=save('five-final-day-audit-refresh-applied',{'checked_at':store.timestamp(),'backup':backup,'selected':selected,'skipped':skipped,'old_source_ids_modified':False,'old_source_evidence_modified':False,'source_requests_made_by_this_script':0,'manual_verification_passes':0})
 print(json.dumps({'receipt':receipt,'selected':selected,'skipped':skipped,'raw_pages_hash_verified':len(raw_checks)},ensure_ascii=False),flush=True)
if __name__=='__main__':
 if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
 main()