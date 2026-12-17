"""Continue the user's explicit omission case ahead of broad historical batches."""
import json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import history,store
store.migrate()
with store.connection() as conn:
 rows=conn.execute("""UPDATE pipeline_queue q SET payload=payload||%s,next_run_at=now()-interval '1 day'
   WHERE q.role='normalization' AND q.state IN ('queued','retry_wait') AND
    (payload->>'job_id'=%s OR payload->>'job_id' IN
      (SELECT id FROM research_jobs WHERE scope->>'organization_id'=%s)) RETURNING q.id""",
   (json.dumps({'priority':'user_requested'}),'68d081c4428f4ada9e474c512c682b46','organization:graceim.ai')).fetchall()
 for row in rows:
  conn.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'normalization','user_omission_priority','queued',%s)",
    (row['id'],json.dumps({'organization_id':'organization:graceim.ai','all_metadata_and_checkpoints_retained':True})))
print(json.dumps({'prioritized_existing_normalization_tasks':len(rows)}),flush=True)
