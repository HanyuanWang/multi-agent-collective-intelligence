import json
import pg_store as s
from browser_cdp import CDP,HOME_FILE,probe
with s.db() as c:st=c.execute('SELECT status FROM browser_state WHERE id=1').fetchone()
if st and st['status'] not in ['disconnected','ready']:raise SystemExit('Real authorization/access block preserved; no repair attempted')
p=CDP()
try:
 p.navigate('https://www.xiaohongshu.com/explore')
 HOME_FILE.write_text(json.dumps({'id':p.tab['id']}),encoding='utf-8')
 result=probe()
 if result['status']=='ready':
  with s.db() as c:
   c.execute("UPDATE browser_state SET status='ready',reason=NULL,updated_at=now() WHERE id=1 AND status IN ('disconnected','ready')")
   c.execute("UPDATE agent_alerts SET resolved_at=now() WHERE kind='disconnected' AND resolved_at IS NULL")
 print(json.dumps(result,ensure_ascii=False),flush=True)
finally:p.ws.close()
