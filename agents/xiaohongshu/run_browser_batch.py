import json,time
import pg_store as s
from worker import tick
from browser_cdp import probe
from browser_executor import browser_status
state=probe();print(json.dumps(state,ensure_ascii=False),flush=True);browser_status(state['status'],state.get('reason'))
if state['status']!='ready':raise SystemExit(2)
with s.db() as c:
 c.execute('UPDATE agent_alerts SET resolved_at=now() WHERE resolved_at IS NULL')
 c.execute("UPDATE collection_jobs SET status='queued',blocked_reason=NULL WHERE status='blocked' AND (blocked_reason LIKE 'LOGIN_%' OR blocked_reason LIKE 'BROWSER_%' OR blocked_reason LIKE 'FREE_TRIAL_ELIGIBILITY%') AND kind='detail'")
for i in range(45):
 tick()
 with s.db() as c:
  count=c.execute('SELECT count(*) AS n FROM raw_notes').fetchone()['n'];state=c.execute('SELECT status,reason FROM browser_state WHERE id=1').fetchone()
 print(json.dumps({'iteration':i,'raw_notes':count,'browser':state},default=str,ensure_ascii=False),flush=True)
 if state and state['status']!='ready':break
 if count>=24:break
 time.sleep(8)
