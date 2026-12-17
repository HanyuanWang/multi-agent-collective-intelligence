"""Continue existing owned recurring source checks; never change manual pauses."""
import json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store
with store.connection() as conn:
 resumed=conn.execute("""UPDATE research_jobs j SET status='retry_wait',next_run_at=now()+interval '1 hour'
  WHERE j.status='dead_letter' AND j.mode='continuous' AND j.scope->>'provider'='official'
  AND COALESCE(j.error->>'code','') NOT IN ('unsafe_url','invalid_scope','unsupported_provider','unsafe_xml')
  AND EXISTS(SELECT 1 FROM source_registry s WHERE s.id=j.scope->>'source_id' AND s.config->>'owner_agent'='research-technology')
  RETURNING j.id,j.error""").fetchall()
 for row in resumed:
  conn.execute("INSERT INTO job_events(job_id,stage,status,message,details) VALUES(%s,'continuous_source_recovery','retry_wait','原持续巡检继续重试，保留原检查点和访问失败原因',%s)",
               (row['id'],json.dumps({'previous_error':row['error'],'checkpoint_preserved':True})))
print(json.dumps({'resumed_existing_recurring_sources':len(resumed),'next_check':'one hour; source remains failed until actual successful response'}),flush=True)
