"""Back up and replay only the17 confirmed legacy database deadlocks."""
import argparse,hashlib,json,os,sys,uuid
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from psycopg.types.json import Jsonb
from rt_agent import history,paper_dedup,store
IDS=('4337148028d54ddaa82b9b16decc2e92','50a0364f4e6c449299ef3206976b5433','66edf445ce48412db38507ba1b38e385','b8b38faebcf847cbaf63d9a7d7586a32','49b196dc9d2949cc8861899ac4b224f5','27a5a6ad0deb401f9fc31f151177a9bd','555b9e7a62304b9d8ef49bfd69ba0554','fb69ba09595b4b4198108abb12b17186','9eaa6c5725284adfb386da83f052b362','9c71fce4c39b494abe322f1ef4702c85','4d32be6d8561483b928ab763354db196','4b835b7416be45d7a660d3d8c0ae58b6','3906d40846374e93baf85b2a224c14cb','c2eff06a58fc4f1fae25e3ebed82ab2b','2150288da3054c81a691de963df2c991','af3497719a264486a2b6f91c7b22db6d','9458095b5fdd4fc3a8e8cc4bf13af5ed')
def save(prefix,value):
 raw=json.dumps(value,ensure_ascii=False,sort_keys=True,indent=2,default=str).encode()
 path=ROOT/'data/acceptance'/(prefix+'-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
 with path.open('xb') as out:out.write(raw);out.flush();os.fsync(out.fileno())
 return {'path':str(path),'sha256':hashlib.sha256(raw).hexdigest()}
def main(apply=False):
 with store.connection() as conn:
  if not apply:conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
  conn.execute("SET LOCAL statement_timeout='15s'")
  rows=conn.execute("SELECT * FROM pipeline_queue WHERE id=ANY(%s) AND role='normalization' AND kind='parse_quarantine' ORDER BY id"+(' FOR UPDATE' if apply else ''),(list(IDS),)).fetchall()
  pages={p['id']:p for p in conn.execute('SELECT * FROM harvest_pages WHERE id=ANY(%s)',([r['payload'].get('page_id') for r in rows],)).fetchall()}
  selected=[];excluded=[]
  for row in rows:
   records=row['payload'].get('records') or [];page=pages.get(row['payload'].get('page_id'))
   valid=bool(row['state']=='needs_review' and page and records and all(str(r.get('error','')).lower().startswith('deadlock detected') and r.get('candidate',{}).get('kind')=='paper' and paper_dedup.normalize_arxiv(r['candidate'].get('url'))==r['candidate'].get('metadata',{}).get('canonical_arxiv_id') for r in records))
   (selected if valid else excluded).append(row)
  report={'checked_at':store.timestamp(),'dry_run':not apply,'fixed_ids':IDS,'selected_count':len(selected),'excluded':[{'id':r['id'],'state':r['state']} for r in excluded],'queue_ids':[],'network_requests':0,'source_payloads_modified':False,'previews_modified':False,'direct_dates_modified':False}
  if apply and selected:
   keys=['arxiv:'+r['candidate']['metadata']['canonical_arxiv_id'] for q in selected for r in q['payload']['records']]
   originals=conn.execute('SELECT to_jsonb(c) candidate,to_jsonb(s) index_state FROM research_candidates c LEFT JOIN paper_index_state s ON s.candidate_id=c.id WHERE c.candidate_key=ANY(%s)',(keys,)).fetchall()
   candidate_ids=[r['candidate']['id'] for r in originals]
   versions=conn.execute('SELECT * FROM candidate_versions WHERE candidate_id=ANY(%s)',(candidate_ids,)).fetchall()
   observations=conn.execute('SELECT * FROM candidate_observations WHERE candidate_id=ANY(%s)',(candidate_ids,)).fetchall()
   report['backup']=save('before-scoped-deadlock-recovery',{'tasks':selected,'pages':list(pages.values()),'originals':originals,'versions':versions,'observations':observations})
   job_id=store.identifier();report['job_id']=job_id
   conn.execute("INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role) VALUES(%s,'backfill','pipeline_managed','retained_source_deadlock_recovery',%s,%s,'pipeline_reference')",(job_id,Jsonb({'provider':'local_metadata_deadlock_recovery','no_network':True,'backup':report['backup']}),Jsonb({'whole_task_item_limit':None,'batch_size':50})))
   for row in selected:
    page=pages[row['payload']['page_id']]
    child=history.enqueue(conn,'normalization','metadata_page','scoped-deadlock-recovery-v2:'+row['id'],{'job_id':job_id,'candidates':[r['candidate'] for r in row['payload']['records']],'page_id':page['id'],'recovery_of':row['id'],'priority':'user_requested','coverage':{'provider':'local_metadata_recovery','endpoint':page['source_url'],'raw_sha256':page['raw_sha256'],'raw_path':page['raw_path'],'source_checked_at':str(page['response_date']),'source_freshness_advanced':False,'backup':report['backup'],'failure_was_database_deadlock_not_source_parse_error':True,'original_quarantine_id':row['id']}})
    conn.execute("UPDATE pipeline_queue SET state='waiting_recovery' WHERE id=%s AND state='needs_review'",(row['id'],))
    conn.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'normalization','scoped_deadlock_recovery_queued','waiting_recovery',%s)",(row['id'],Jsonb({'recovery_task':child,'backup':report['backup'],'original_error_retained':True})))
    report['queue_ids'].append(child)
 proof=save('scoped-deadlock-recovery-'+('applied' if apply else 'dry-run'),report)
 print(json.dumps({'proof':proof,'selected_count':len(selected),'queue_ids':report['queue_ids'],'job_id':report.get('job_id')},ensure_ascii=False),flush=True)
if __name__=='__main__':
 parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');main(parser.parse_args().apply)