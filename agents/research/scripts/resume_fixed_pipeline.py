"""Retry only diagnosed parser/schema fixes, preserving checkpoints and errors."""
import json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import history,store
store.migrate()
with store.connection() as conn:
 fixed=conn.execute("""UPDATE pipeline_queue SET next_run_at=now() WHERE state='retry_wait'
  AND ((role='normalization' AND error->>'code'='UndefinedColumn')
       OR (kind='proceedings_page' AND error->>'code'='proceedings_manifest_empty')) RETURNING id,error,cursor"""
 ).fetchall()
 for row in fixed:
  conn.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) SELECT id,role,'implementation_fix_retry','queued',%s FROM pipeline_queue WHERE id=%s",
               (json.dumps({'previous_error':row['error'],'checkpoint_preserved':True}),row['id']))
 # Repair only evidenced first-submission dates affected by the sparse-update bug.
 repaired=conn.execute("""UPDATE paper_index_state SET index_date=first_submitted_at,date_basis='arxiv_first_submission',date_precision='day',
   target_membership=CASE WHEN first_submitted_at BETWEEN %s::date AND %s::date THEN 'in_target' ELSE 'out_of_target' END
   WHERE first_submitted_at IS NOT NULL AND index_date IS DISTINCT FROM first_submitted_at RETURNING candidate_id""",
  (history.START,history.END)).fetchall()
print(json.dumps({'retrying_fixed_tasks':len(fixed),'repaired_evidenced_dates':len(repaired),'history_retained':True}),flush=True)
