"""Fair lane dispatcher: discovery cannot be starved by details or model backlog."""
import json,uuid,time,datetime
import pg_store as s
from browser_executor import browser_status,log
from browser_cdp import probe,BrowserBlocked
from adapters import adapter_for,ProviderUnavailable

def choose(c,policy,preferred_lane=None,job_id=None):
 from durable_pipeline import policy as pipeline_policy
 control=pipeline_policy()
 # Reconcile persisted bodies before selecting any browser request. No HTTP for already-fetched notes.
 c.execute("UPDATE collection_jobs j SET status='completed',coverage_status='already_obtained_no_request',finished_at=now(),blocked_reason=NULL WHERE j.kind='detail' AND j.status IN ('queued','retry') AND EXISTS(SELECT 1 FROM raw_notes n WHERE j.task_key='note:'||n.note_id AND length(coalesce(n.body,''))>0)")
 if job_id:
  return c.execute("SELECT j.* FROM collection_jobs j WHERE j.id=%s AND j.kind='detail' AND j.status IN ('queued','retry') AND j.next_run<=now() AND NOT EXISTS(SELECT 1 FROM raw_notes n WHERE j.task_key='note:'||n.note_id AND length(coalesce(n.body,''))>0) FOR UPDATE SKIP LOCKED",(job_id,)).fetchone()
 if control.get('fetch_test_active'):return None
 attempt_count=c.execute('SELECT count(*) AS n FROM job_attempts').fetchone()['n']
 cycle=policy['dispatch_cycle'];lane=preferred_lane or cycle[attempt_count%len(cycle)]
 daily=c.execute("SELECT count(*) AS n FROM job_attempts WHERE started_at>=date_trunc('day',now()) AND provider='browser' AND job_id IN(SELECT id FROM collection_jobs WHERE kind='detail')").fetchone()['n']
 from durable_pipeline import pressure
 backpressure=pressure(c)
 for wanted in [lane]+[x for x in dict.fromkeys(cycle) if x!=lane]:
  if backpressure['pause_discovery'] and wanted in ('keyword','account'):continue
  if wanted=='detail' and daily>=policy['detail_jobs_per_day']:continue
  query="""SELECT j.* FROM collection_jobs j LEFT JOIN search_keywords kw ON kw.keyword=j.target AND j.kind='keyword'
  LEFT JOIN source_accounts sa ON sa.id=CASE WHEN j.kind='account' THEN j.target WHEN j.kind='detail' THEN j.cursor->>'author_id' ELSE NULL END
  WHERE j.status IN ('queued','retry') AND j.next_run<=now() AND j.kind=%s
  AND (j.kind<>'account' OR sa.research_status IN ('priority_candidate','promising_candidate'))
  ORDER BY CASE WHEN j.kind='keyword' THEN CASE WHEN j.target ~ '(融资|获投|领投|跟投|追加投资|增资|公司成立|成立公司|创办|离职创业)' THEN 0 ELSE 1 END ELSE 0 END,
  CASE WHEN j.kind='keyword' AND j.cursor ? 'query_group' THEN 0 ELSE 1 END,
  CASE WHEN j.kind='detail' THEN -coalesce((j.cursor->>'research_signal')::int,0)+CASE WHEN coalesce((j.cursor->>'research_signal')::int,0)<0 THEN 15 WHEN sa.research_status='priority_candidate' THEN -30 WHEN sa.research_status='promising_candidate' THEN -15 WHEN sa.research_status='low_signal' THEN 15 ELSE 0 END WHEN sa.research_status='priority_candidate' THEN -5 WHEN sa.research_status='promising_candidate' THEN -4 ELSE 0 END,
  CASE WHEN j.kind IN ('account','detail') THEN -coalesce(sa.research_score,0) ELSE 0 END,
  CASE WHEN j.kind='keyword' THEN (SELECT count(*) FROM collection_jobs prev JOIN search_keywords pk ON pk.keyword=prev.target WHERE prev.kind='keyword' AND prev.started_at IS NOT NULL AND pk.layer=kw.layer) ELSE 0 END,
  j.created_at FOR UPDATE OF j SKIP LOCKED LIMIT 1"""
  job=c.execute(query,(wanted,)).fetchone()
  if job:return job
 return None

def tick(preferred_lane=None,exclusive_lane=False,job_id=None):
 from durable_pipeline import policy as pipeline_policy
 if job_id is None and pipeline_policy().get('fetch_test_active'):return False
 policy=json.loads((s.ROOT/'throughput-policy.json').read_text(encoding='utf-8-sig'))
 if exclusive_lane:policy['dispatch_cycle']=[preferred_lane]
 with s.db() as lock:
  if not lock.execute("SELECT pg_try_advisory_lock(hashtext('xhs_browser_worker')) AS ok").fetchone()['ok']:return False
  try:
   with s.db() as c:
    state=c.execute('SELECT * FROM browser_state WHERE id=1').fetchone()
    if state and state['status'] in ['blocked','login_required']:return False
    if state and state.get('next_allowed_at') and state['next_allowed_at']>datetime.datetime.now(datetime.timezone.utc):return False
    if state and state['status']=='disconnected':
     # Transport failure is not an authorization failure; re-probe existing visible session only.
     if (datetime.datetime.now(datetime.timezone.utc)-state['updated_at']).total_seconds()<30:return False
   st=probe();browser_status(st['status'],st.get('reason'))
   if st['status']!='ready':return False
   with s.db() as c:c.execute("UPDATE agent_alerts SET resolved_at=now() WHERE kind='disconnected' AND resolved_at IS NULL")
   with s.db() as c:
    # After a manual restriction recovery, prove a real body can be read before
    # resuming broad search. The durable recovery counter is shared by runners.
    chosen_lane='detail' if state and state.get('recovery_remaining')==5 else preferred_lane
    j=choose(c,policy,chosen_lane,job_id=job_id)
    if not j:return False
    c.execute("UPDATE browser_state SET next_allowed_at=now()+interval '60 seconds',recovery_remaining=recovery_remaining-1 WHERE id=1 AND recovery_remaining>0")
    attempt=uuid.uuid4();c.execute("INSERT INTO job_attempts(id,job_id,status,provider) VALUES(%s,%s,'running',%s)",(attempt,j['id'],j['cursor'].get('provider','browser')))
    c.execute("UPDATE collection_jobs SET status='running',started_at=now(),attempts=attempts+1 WHERE id=%s",(j['id'],))
   log(j['id'],'running','Fair-dispatch visible DOM text read; provider independent')
   try:
    adapter_for(j).execute(j)
    with s.db() as c:
     row=c.execute('SELECT status,returned_count,structured_count,inserted_count FROM collection_jobs WHERE id=%s',(j['id'],)).fetchone()
     c.execute('UPDATE job_attempts SET status=%s,finished_at=now(),returned_count=%s,inserted_count=%s WHERE id=%s',(row['status'],max(0,row['returned_count']-j['returned_count']),row['inserted_count'],attempt))
   except ProviderUnavailable as e:
    with s.db() as c:
     c.execute("UPDATE collection_jobs SET status='blocked',blocked_reason=%s WHERE id=%s",(str(e),j['id']))
     c.execute("UPDATE job_attempts SET status='provider_unavailable',error=%s,finished_at=now() WHERE id=%s",(str(e),attempt))
   except BrowserBlocked as e:
    browser_status('blocked',str(e))
    with s.db() as c:
     c.execute("UPDATE collection_jobs SET status='blocked',blocked_reason=%s WHERE id=%s",(str(e),j['id']))
     c.execute("UPDATE job_attempts SET status='access_blocked',error=%s,finished_at=now() WHERE id=%s",(str(e),attempt))
    log(j['id'],'blocked',str(e))
   except Exception as e:
    reason=type(e).__name__+': '+str(e)[:500]
    with s.db() as c:
     status='paused' if 'BODY_MISSING' in reason else 'failed' if j['attempts']>=2 else 'retry'
     c.execute("UPDATE collection_jobs SET status=%s,blocked_reason=%s,next_run=now()+interval '10 minutes' WHERE id=%s",(status,reason,j['id']))
     c.execute("UPDATE job_attempts SET status=%s,error=%s,finished_at=now() WHERE id=%s",(status,reason,attempt))
    log(j['id'],'retry_or_failed',reason)
   return True
  finally:lock.execute("SELECT pg_advisory_unlock(hashtext('xhs_browser_worker'))")

def recover():
 with s.db() as c:
  if not c.execute("SELECT pg_try_advisory_lock(hashtext('xhs_browser_worker')) AS ok").fetchone()['ok']:return
  try:
   c.execute("UPDATE collection_jobs SET status='retry',blocked_reason='Interrupted; replay saved discovery IDs and cursor',next_run=now() WHERE status='running' AND started_at<now()-interval '5 minutes'")
   c.execute("UPDATE job_attempts SET status='interrupted',finished_at=now() WHERE status='running' AND started_at<now()-interval '5 minutes'")
  finally:c.execute("SELECT pg_advisory_unlock(hashtext('xhs_browser_worker'))")
if __name__=='__main__':
 while True:
  try:
   from scheduler import schedule_due
   schedule_due();recover();tick()
  except Exception as e:
   print('Worker infrastructure error:',type(e).__name__,flush=True)
   try:
    with s.db() as c:c.execute("INSERT INTO job_logs(status,detail) VALUES('worker_error',%s)",(type(e).__name__,))
   except Exception:pass
  time.sleep(1)
