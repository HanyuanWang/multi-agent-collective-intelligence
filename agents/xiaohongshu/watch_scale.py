import json,time
import pg_store as s
from scale_admin import status
from worker import tick
until=time.monotonic()+7200
last=-1
while time.monotonic()<until:
 with s.db() as c:
  batch=c.execute('SELECT * FROM batch_runs ORDER BY started_at DESC LIMIT 1').fetchone()
  n=c.execute("SELECT count(DISTINCT target) AS n FROM collection_jobs WHERE kind='keyword' AND started_at>=%s",(batch['started_at'],)).fetchone()['n']
  browser=c.execute('SELECT status,reason FROM browser_state WHERE id=1').fetchone()
 if n//5!=last:
  status();last=n//5
 if browser and browser['status']!='ready':print(json.dumps({'status':'requires_user_verification','browser':browser},ensure_ascii=False),flush=True);break
 if n>=100:
  with s.db() as c:c.execute("UPDATE batch_runs SET status='search_test_100_executed',finished_at=now() WHERE id=%s",(batch['id'],))
  print('100 distinct real search tasks have execution timestamps; see per-task outcomes, not historical completeness.',flush=True);status();break
 time.sleep(30)
else:print('Audit watch time limit; persistent background work continues.',flush=True)
