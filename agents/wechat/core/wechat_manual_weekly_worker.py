"""Investment-host consumer of manual jobs in the existing durable queue.

Legacy shared consumers only claim QUEUED. MANUAL_QUEUED is deliberately
exclusive to this consumer, without changing the research host's runtime.
"""
import threading
from datetime import datetime,timezone
import wi_db as db
import wechat_shared_queue as queue
from wi_channels import sanitize
THREAD=None
LAST_TICK=None
LAST_RESULT=None

def process_one():
 with db.connection() as guard:
  if not guard.execute("SELECT pg_try_advisory_lock(hashtext('investment-manual-weekly-worker')) ok").fetchone()['ok']:return {'status':'BUSY'}
  try:
   with db.connection() as c:
    c.execute("UPDATE wechat_agent_business.collection_plans SET status='MANUAL_QUEUED' WHERE agent_id='investment' AND request->>'mode'='manual_weekly' AND status='RUNNING'")
    plan=c.execute("""UPDATE wechat_agent_business.collection_plans SET status='RUNNING',attempts=attempts+1
     WHERE plan_id=(SELECT plan_id FROM wechat_agent_business.collection_plans WHERE agent_id='investment'
      AND request->>'mode'='manual_weekly' AND status='MANUAL_QUEUED' AND attempts<4
      ORDER BY created_at,plan_id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *""").fetchone()
   if not plan:return {'status':'IDLE'}
   try:queue.execute(plan)
   except Exception as e:
    message=sanitize(str(e))[:700];status=next((s for s in ('BUDGET_PAUSED','AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED','CACHE_ONLY_PAUSED') if s in message),'FAILED')
    queue.update(plan['plan_id'],status=status,error=message)
   return {'plan_id':plan['plan_id'],'status':db.one('SELECT status FROM wechat_agent_business.collection_plans WHERE plan_id=%s',(plan['plan_id'],))['status']}
  finally:guard.execute("SELECT pg_advisory_unlock(hashtext('investment-manual-weekly-worker'))")

def loop():
 global LAST_TICK,LAST_RESULT
 while not queue.STOP.wait(2):
  try:
   from wechat_business_jobs import process_one as extract_one
   from wechat_yuanbao_worker import process_one as body_one
   body_one()
   extract_one(manual=True)
   from wechat_yuanbao_browser import process_one as search_one
   search_one()
   LAST_RESULT=process_one();LAST_TICK=datetime.now(timezone.utc).isoformat()
  except Exception as e:db.log('手动周度队列待恢复',level='error',details={'error':sanitize(str(e))[:400]})

def start():
 global THREAD
 if THREAD and THREAD.is_alive():return
 THREAD=threading.Thread(target=loop,name='investment-manual-weekly-worker',daemon=True);THREAD.start()

def runtime():
 import hashlib,marshal,os
 from wi_collection_ui import request
 from wechat_manual_weekly_policy import screen_article
 import wechat_company_sector as sector
 import wechat_financing_rules as funding
 fingerprint=lambda fn:hashlib.sha256(marshal.dumps(fn.__code__)).hexdigest()
 return {'pid':os.getpid(),'thread_alive':bool(THREAD and THREAD.is_alive()),'last_tick':LAST_TICK,
  'classification_runtime':{'sector_version':sector.VERSION,'sector_module':sector.__file__,
    'sector_assignment_code':fingerprint(sector.persist_assignment),'financing_version':funding.VERSION,
    'financing_module':funding.__file__,'financing_code':fingerprint(funding.normalize)},
  'last_result':LAST_RESULT,'consumer':'MANUAL_QUEUED','loaded_code':{'execute':fingerprint(queue.execute),'provider_budget':fingerprint(request),'screening':fingerprint(screen_article)}}
