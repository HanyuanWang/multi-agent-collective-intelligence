"""Advance only already-seeded, error-free native original-date proofs.

Source/candidate/version/observation/task evidence is backed up before due and
priority change. No dates, source denominators, checkpoints or states are set.
"""
import argparse,hashlib,json,os,sys,uuid
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from psycopg.types.json import Jsonb
from rt_agent import acquisition,store,record_repair
CID='1103c7c657794d1688b84dec346aac0c'
def save(prefix,doc):
 raw=json.dumps(doc,ensure_ascii=False,sort_keys=True,indent=2,default=str).encode();p=ROOT/'data/acceptance'/(prefix+'-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
 with p.open('xb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
 return {'path':str(p),'sha256':hashlib.sha256(raw).hexdigest()}
def main(apply=False):
 with store.connection() as c:
  if not apply:c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
  c.execute("SET LOCAL statement_timeout='20s'");c.execute("SET LOCAL work_mem='16MB'")
  scopes=c.execute("SELECT * FROM submission_census_scopes WHERE campaign_id=%s AND parent_id IS NULL AND source_complete AND jsonb_array_length(date_unverified_ids)>0 ORDER BY id",(CID,)).fetchall();assert all(s['campaign_id']==CID and s['parent_id'] is None for s in scopes)
  recorded_pending=set(v for s in scopes for v in s['date_unverified_ids']);pending=recorded_pending-record_repair._strong(c,sorted(recorded_pending));sids=[s['id'] for s in scopes]
  tasks=c.execute("SELECT * FROM pipeline_queue WHERE kind='arxiv_record_repair' AND payload->>'census_id'=ANY(%s) ORDER BY id"+(' FOR UPDATE' if apply else ''),(sids,)).fetchall()
  active=[t for t in tasks if t['state'] in record_repair.CLAIMABLE and pending.intersection(t['payload']['ids'])]
  # Fetch-completed items can still await their ordinary normalization child;
  # retain those parent claims instead of duplicating their request. Existing
  # force tasks keep their live cursor/error/cooldown unchanged.
  covered=set(v for t in active if t['payload'].get('force') for v in t['payload']['ids'])
  todo=set(pending-covered);eligible=[]
  choices=[t for t in active if not t['payload'].get('force') and t['state']=='queued' and not t['error'] and not t['claimed_by']]
  while todo:
   best=max(choices,key=lambda t:len(todo.intersection(t['payload']['ids'])),default=None)
   if not best or not todo.intersection(best['payload']['ids']):break
   eligible.append(best);todo.difference_update(best['payload']['ids']);choices.remove(best)
  covered.update(v for t in eligible for v in t['payload']['ids'])
  uncovered=sorted(pending-covered)
  candidates=c.execute('SELECT * FROM research_candidates WHERE candidate_key=ANY(%s)',(['arxiv:'+v for v in sorted(pending)],)).fetchall();cids=[v['id'] for v in candidates]
  versions=c.execute('SELECT * FROM candidate_versions WHERE candidate_id=ANY(%s)',(cids,)).fetchall()
  observations=c.execute('SELECT * FROM candidate_observations WHERE candidate_id=ANY(%s)',(cids,)).fetchall()
  pages=c.execute('SELECT p.* FROM submission_census_pages p JOIN submission_census_scopes s ON s.id=p.scope_id AND s.generation=p.generation WHERE s.id=ANY(%s)',(sids,)).fetchall()
  bodies={p['raw_sha256']:p['raw_path'] for p in pages}
  for sha,path in bodies.items():
   path=Path(path).resolve();assert acquisition.allowed_raw_path(path) and hashlib.sha256(path.read_bytes()).hexdigest()==sha
  backup=save('before-native-current-date-priority',{'checked_at':store.timestamp(),'scopes':scopes,'tasks':tasks,'candidates':candidates,'versions':versions,'observations':observations,'source_pages':pages,'raw_body_hashes_verified':list(bodies),'pending_ids':sorted(pending),'active_or_selected_proof_claims':sorted(covered),'recorded_pending_ids':sorted(recorded_pending),'uncovered_ids':uncovered})
  advanced=[]
  if apply:
   if uncovered:raise ValueError('Native queued proof coverage incomplete; retained diagnostic, no task modified')
   for t in eligible:
    c.execute("UPDATE pipeline_queue SET next_run_at=now(),payload=payload||%s WHERE id=%s",(Jsonb({'force':True,'priority':'user_requested'}),t['id']))
    c.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'historical','native_original_date_proof_priority_advanced','queued',%s)",(t['id'],Jsonb({'backup':backup,'reason':'prioritize current user-requested weak date proofs; native official GetRecord remains rate limited','pending_id_overlap':sorted(pending.intersection(t['payload']['ids']))})))
    advanced.append({'id':t['id'],'ids':len(t['payload']['ids']),'cursor':t['cursor']})
 proof=save('native-current-date-priority-'+('applied' if apply else 'dry-run'),{'checked_at':store.timestamp(),'backup':backup,'unique_pending':len(pending),'covered_pending':len(pending&covered),'uncovered_ids':uncovered,'advanced':advanced,'eligible_task_ids':[t['id'] for t in eligible],'manual_state_date_source_or_cursor_changes':0,'raw_bodies_verified':len(bodies)})
 print(json.dumps({'receipt':proof,'unique_pending':len(pending),'covered_pending':len(pending&covered),'uncovered_ids':uncovered,'advanced':advanced,'eligible_count':len(eligible)},ensure_ascii=False))
if __name__=='__main__':
 if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
 p=argparse.ArgumentParser();p.add_argument('--apply',action='store_true');main(p.parse_args().apply)
