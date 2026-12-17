"""One bounded retry of an actual transient failure, sharing the existing model lock."""
import sys,json,uuid
from pathlib import Path
root=Path(r'D:\YanXu\investment-agent\xiaohongshu-intelligence');sys.path.insert(0,str(root));import pg_store as s
from psycopg.types.json import Jsonb
import model_review,durable_pipeline as p
from pipeline_worker import PROMPT
with s.db() as lock:
 if not lock.execute("SELECT pg_try_advisory_lock(hashtext('xhs_model_review')) ok").fetchone()['ok']:
  print('model_busy_no_interruption');raise SystemExit()
 try:
  with s.db() as c:
   used=c.execute("SELECT count(*) n FROM model_calls WHERE provider='durable_pipeline_extract' AND started_at>=current_date").fetchone()['n']
   if used>=p.policy()['new_model_calls_daily_limit']:print('model_daily_budget_pause');raise SystemExit()
   n=c.execute("""SELECT n.note_id,n.body,n.payload->>'title' title FROM raw_notes n JOIN note_analysis a USING(note_id)
    WHERE a.model_result IS NULL AND length(n.body)>0 AND EXISTS(SELECT 1 FROM model_calls mc WHERE provider='durable_pipeline_extract' AND status='failed' AND error='ValueError:timeout_or_transport' AND mc.note_ids ? n.note_id AND finished_at<now()-interval '10 minutes')
    AND (SELECT count(*) FROM model_calls mc WHERE provider='durable_pipeline_extract' AND mc.note_ids ? n.note_id)<2 LIMIT 1""").fetchone()
  if not n:print('no_eligible_transient_failure');raise SystemExit()
  sys.path.insert(0,str(root.parent));from chatgpt_auth import SESSION
  SESSION.restore();state=SESSION.status()
  if not state.get('ready'):raise RuntimeError('model_authorization_required')
  call=uuid.uuid4()
  with s.db() as c:c.execute("INSERT INTO model_calls(id,provider,model,status,note_ids) VALUES(%s,'durable_pipeline_extract',%s,'running',%s)",(call,state['model'],Jsonb([n['note_id']])))
  try:
   payload={'notes':[dict(n,body=n['body'][:6000])]};answer=SESSION.infer(PROMPT,payload,timeout=180);result=model_review.validate(answer,payload['notes'])
   with s.db() as c:
    model_review.save_results(c,result,call,state['model'],'durable-pipeline-transient-retry-once')
    c.execute("UPDATE model_calls SET status='completed',finished_at=now() WHERE id=%s",(call,))
    c.execute("UPDATE pipeline_tasks SET status='queued',next_run=now(),error=NULL WHERE note_id=%s AND stage='EXTRACT' AND status IN ('deferred','waiting_model')",(n['note_id'],))
   print(json.dumps({'status':'model_retry_completed','note_id':n['note_id'],'call_id':str(call)}))
  except Exception as e:
   with s.db() as c:c.execute("UPDATE model_calls SET status='failed',finished_at=now(),error=%s WHERE id=%s",(type(e).__name__+':'+model_review.model_failure_code(e),call))
   print(json.dumps({'status':'model_retry_failed','reason':type(e).__name__}));raise
 finally:lock.execute("SELECT pg_advisory_unlock(hashtext('xhs_model_review'))")
