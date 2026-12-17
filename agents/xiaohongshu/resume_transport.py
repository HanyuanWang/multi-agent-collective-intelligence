import json
import pg_store as s
from browser_cdp import probe
with s.db() as c:old=c.execute('SELECT status,reason FROM browser_state WHERE id=1').fetchone()
st=probe()
transport=old and (old['status']=='disconnected' or (old['status']=='login_required' and old['reason']=='Login not confirmed from visible navigation'))
if transport and st['status']=='ready':
 with s.db() as c:
  c.execute("UPDATE browser_state SET status='ready',reason=NULL,updated_at=now() WHERE id=1 AND status=%s AND reason IS NOT DISTINCT FROM %s",(old['status'],old['reason']))
  c.execute("UPDATE agent_alerts SET resolved_at=now() WHERE kind='disconnected' AND resolved_at IS NULL")
  c.execute("INSERT INTO job_logs(status,detail) VALUES('transport_recovered','Existing visible homepage session ready; no captcha/login override')")
 print('Transient transport recovered; original public session still ready',flush=True)
else:print(json.dumps({'previous':old,'current':st},ensure_ascii=False),flush=True)
