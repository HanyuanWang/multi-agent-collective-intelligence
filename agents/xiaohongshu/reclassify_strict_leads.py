import datetime,json
import pg_store as s
from lead_admission import stage,verify_pending
with s.db() as c:
 c.execute("SET lock_timeout='180s'")
 c.execute("SELECT pg_advisory_lock(hashtext('xhs_model_review'))")
 c.execute("SELECT pg_advisory_lock(hashtext('xhs_browser_worker'))")
 try:
  rows=c.execute("SELECT n.note_id,n.body,a.model_result,a.model_status FROM raw_notes n LEFT JOIN note_analysis a USING(note_id)").fetchall()
  counts={}
  for row in rows:
   result=row['model_result'] or {'category':'unreviewed','claims':[]}
   if row['model_status']=='screen_reviewed':result=dict(result,review_stage='screen')
   state=stage(c,row['note_id'],result,row['body'] or '');counts[state]=counts.get(state,0)+1
  c.execute("INSERT INTO job_logs(status,detail) VALUES('strict_admission_reclassified',%s)",(json.dumps({'counts':counts,'original_rows_preserved':True}),))
 finally:
  c.execute("SELECT pg_advisory_unlock(hashtext('xhs_browser_worker'))")
  c.execute("SELECT pg_advisory_unlock(hashtext('xhs_model_review'))")
print(json.dumps({'reclassified':counts},ensure_ascii=True),flush=True)
print(json.dumps(verify_pending(1000),ensure_ascii=True),flush=True)
from source_selection import refresh_sources
print(json.dumps({'accounts_reassessed':refresh_sources()}),flush=True)
