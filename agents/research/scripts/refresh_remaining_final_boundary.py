"""Back up and natively refresh the remaining17 final-boundary source scopes.

Twelve have direct newer official category-tag observations; five receive an
ordinary freshness check without an omission claim. The original five gen3
references continue reconciliation. No source IDs/totals or passes are inserted.
"""
import hashlib,json,os,sys,uuid
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from psycopg.types.json import Jsonb
from rt_agent import acquisition,store
CID='1103c7c657794d1688b84dec346aac0c';EXCLUDE=['cs.AI','cs.LG','cs.MA','q-bio.BM','q-bio.NC']
OBS=ROOT/'data/acceptance/cross-category-new-source-observations-20261104T051928859085Z-0335dc35.json';OBS_SHA='8fdd9387312a4d47a17aa4001dcc189bd73959fbcae34c99e0d573a70fae43b5'
def save(prefix,doc):
 raw=json.dumps(doc,ensure_ascii=False,sort_keys=True,indent=2,default=str).encode('utf-8');path=ROOT/'data/acceptance'/(prefix+'-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
 with path.open('xb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
 return {'path':str(path),'sha256':hashlib.sha256(raw).hexdigest()}
def main():
 raw=OBS.read_bytes();assert hashlib.sha256(raw).hexdigest()==OBS_SHA
 positives={r['category']:r for r in json.loads(raw)['new_source_observations_by_category']}
 with store.connection() as c:
  c.execute("SET LOCAL statement_timeout='20s'")
  scopes=c.execute("SELECT * FROM submission_census_scopes WHERE campaign_id=%s AND parent_id IS NULL AND start_date='2026-11-01' AND end_date='2026-11-02' AND category<>ALL(%s) ORDER BY id FOR UPDATE",(CID,EXCLUDE)).fetchall();assert len(scopes)==17
  tasks=c.execute('SELECT * FROM pipeline_queue WHERE identity_key=ANY(%s) ORDER BY id FOR UPDATE',(['submission-census:'+s['id'] for s in scopes],)).fetchall();assert len(tasks)==17
  pages=c.execute('SELECT * FROM submission_census_pages WHERE scope_id=ANY(%s) ORDER BY scope_id,generation,created_at',([s['id'] for s in scopes],)).fetchall()
  audits=c.execute("SELECT * FROM coverage_audits WHERE campaign_id=%s AND sample_start='2026-11-02' AND sample_end='2026-11-02' AND category<>ALL(%s) ORDER BY id FOR UPDATE",(CID,EXCLUDE)).fetchall();assert len(audits)==17
  audit_tasks=c.execute('SELECT * FROM pipeline_queue WHERE identity_key=ANY(%s) ORDER BY id FOR UPDATE',(['audit:'+a['id'] for a in audits],)).fetchall();assert len(audit_tasks)==17
  bodies={p['raw_sha256']:p['raw_path'] for p in pages}
  for a in audits:
   for e in a['source_evidence']:bodies[e['coverage']['raw_sha256']]=e['coverage']['raw_path']
  for sha,path in bodies.items():
   path=Path(path).resolve();assert acquisition.allowed_raw_path(path) and path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==sha
  backup=save('before-remaining17-final-boundary-refresh',{'scopes':scopes,'tasks':tasks,'all_original_pages':pages,'audits':audits,'audit_tasks':audit_tasks,'raw_body_hashes_verified':list(bodies)})
  by_scope={t['payload']['census_id']:t for t in tasks};by_audit={t['payload']['audit_id']:t for t in audit_tasks};changed=[];skipped=[]
  for s in scopes:
   t=by_scope[s['id']]
   if s['generation']!=2 or t['state'] in ('running','paused','cancelled','canceled'):
    skipped.append({'kind':'scope','id':s['id'],'generation':s['generation'],'state':t['state']});continue
   if not s['source_complete'] or s['state'] not in ('verified','reference_refresh_needed','gaps_found'):
    skipped.append({'kind':'scope','id':s['id'],'generation':s['generation'],'state':s['state']});continue
   reason='direct_new_official_source_category_observations' if s['category'] in positives else 'routine_freshness_check_after_new_official_index_release_no_omission_asserted'
   error={'code':'final_boundary_source_refresh_requested','reason':reason,'backup':backup,'new_source_observations':{'path':str(OBS),'sha256':OBS_SHA} if s['category'] in positives else None}
   c.execute("UPDATE submission_census_scopes SET state='reference_refresh_needed',error=%s,updated_at=now() WHERE id=%s",(Jsonb(error),s['id']))
   c.execute("UPDATE pipeline_queue SET state=CASE WHEN state='completed' THEN 'queued' ELSE state END,payload=payload||%s,completed_at=NULL,next_run_at=CASE WHEN error IS NULL THEN now() ELSE next_run_at END WHERE id=%s",(Jsonb({'source_page_size':100,'priority':'user_requested','force':True}),t['id']))
   c.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'historical','final_boundary_reference_refresh_queued','reference_refresh_needed',%s)",(t['id'],Jsonb(error)))
   changed.append({'kind':'scope','id':s['id'],'category':s['category'],'next_native_generation':3,'reason':reason})
  for a in audits:
   t=by_audit[a['id']]
   if t['state']!='completed' or a['state']!='verified':
    skipped.append({'kind':'audit','id':a['id'],'state':t['state']});continue
   generation=int(a['source_evidence'][-1].get('reference_generation',1))+1
   error={'code':'final_boundary_day_reference_refresh_requested','reason':'refresh the same predeclared final day after official index release; no extra missing-ID assumption','backup':backup}
   c.execute("UPDATE coverage_audits SET state='refresh_queued',error=%s WHERE id=%s",(Jsonb(error),a['id']))
   c.execute("UPDATE pipeline_queue SET state='queued',cursor='{}',payload=payload||%s,error=NULL,completed_at=NULL,next_run_at=now() WHERE id=%s",(Jsonb({'reference_generation':generation,'priority':'user_requested','force':True}),t['id']))
   c.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'linking','final_boundary_day_refresh_queued','queued',%s)",(t['id'],Jsonb(error)))
   changed.append({'kind':'audit','id':a['id'],'category':a['category'],'next_native_generation':generation})
 report=save('remaining17-final-boundary-refresh-applied',{'checked_at':store.timestamp(),'backup':backup,'changes':changed,'skipped':skipped,'source_ids_or_totals_directly_changed':False,'old_source_pages_modified':False,'manual_verification_passes':0,'raw_bodies_hash_verified':len(bodies)})
 print(json.dumps({'receipt':report,'scopes_queued':sum(r['kind']=='scope' for r in changed),'audits_queued':sum(r['kind']=='audit' for r in changed),'skipped':skipped,'raw_bodies_hash_verified':len(bodies)},ensure_ascii=False),flush=True)
if __name__=='__main__':
 if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
 main()