import time,json
import pg_store as s
until=time.monotonic()+45
with s.db() as c:
 while time.monotonic()<until:
  if c.execute("SELECT pg_try_advisory_lock(hashtext('xhs_model_review')) AS ok").fetchone()['ok']:
   try:
    rows=c.execute("UPDATE model_calls SET status='interrupted',finished_at=now(),error='Review process restarted before result commit' WHERE status='running' RETURNING id").fetchall();print('Orphaned review attempts marked interrupted:',len(rows),flush=True)
   finally:c.execute("SELECT pg_advisory_unlock(hashtext('xhs_model_review'))")
   break
  time.sleep(3)
 else:print('Live model call still running; no status changed',flush=True)
