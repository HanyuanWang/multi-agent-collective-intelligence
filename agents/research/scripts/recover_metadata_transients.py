"""Retry retained DB-transient quarantines; do not hide real parsing failures."""
import json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import history,normalization,store
from psycopg.types.json import Jsonb

if __name__=='__main__':
 rows=store.rows("SELECT * FROM pipeline_queue WHERE kind='parse_quarantine' AND state='needs_review'")
 selected=[r for r in rows if r['payload'].get('records') and all('deadlock detected' in str(v.get('error','')).lower() for v in r['payload']['records'])]
 job=store.create_job('backfill',{'provider':'local_metadata_recovery','no_network':True},
                      {'whole_task_item_limit':None}) if selected else None
 recovered=[]
 with store.connection() as conn:
  if job:conn.execute("UPDATE research_jobs SET status='pipeline_managed',processing_role='pipeline_reference' WHERE id=%s",(job['id'],))
  for row in selected:
   candidates=[record['candidate'] for record in row['payload']['records']]
   task_id=history.enqueue(conn,'normalization','metadata_page','database-transient-recovery:'+row['id'],
      {'job_id':job['id'],'candidates':candidates,'page_id':row['payload'].get('page_id'),
       'recovery_of':row['id'],'priority':'user_requested',
       'coverage':{'source':'retained actual raw-page candidates','failure_was_database_deadlock_not_source_parse_error':True}})
   conn.execute("UPDATE pipeline_queue SET state='waiting_recovery' WHERE id=%s",(row['id'],))
   conn.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'normalization','database_transient_recovery_queued','queued',%s)",
      (row['id'],Jsonb({'recovery_task':task_id,'original_payload_and_error_retained':True})))
   recovered.append(task_id)
 # Apply the corrected precision policy to the existing preview without changing
 # source metadata, version or the original source check timestamp.
 previews=store.rows("SELECT c.*,v.id AS version_id FROM research_candidates c JOIN candidate_versions v ON v.id=c.current_metadata_version WHERE c.kind='research_output'")
 for row in previews:
  normalization.save_classification(row['id'],row['version_id'],{'url':row['canonical_url'],'kind':row['kind'],'title':row['title'],'metadata':row['metadata']})
 print(json.dumps({'retained_deadlocks_requeued':len(recovered),'genuine_parser_quarantines_untouched':len(rows)-len(selected),
    'research_previews_precision_reprocessed':len(previews),'no_source_refetch':True}),flush=True)
