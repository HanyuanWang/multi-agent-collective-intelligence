"""Finite first-stage execution audit; shares the one-browser lock and normal pacing."""
import json,time
import pg_store as s
from worker import tick
from scale_admin import status
last=-1
until=time.monotonic()+7200
while time.monotonic()<until:
 with s.db() as c:
  b=c.execute('SELECT * FROM batch_runs ORDER BY started_at DESC LIMIT 1').fetchone()
  n=c.execute("SELECT count(DISTINCT target) AS n FROM collection_jobs WHERE kind='keyword' AND started_at>=%s",(b['started_at'],)).fetchone()['n']
  browser=c.execute('SELECT status,reason FROM browser_state WHERE id=1').fetchone()
 if n//5!=last:status();last=n//5
 if browser and browser['status']!='ready':print(json.dumps({'status':'blocked','reason':browser['reason']}),flush=True);break
 if n>=100:
  with s.db() as c:c.execute("UPDATE batch_runs SET status='100_distinct_searches_executed',finished_at=now() WHERE id=%s",(b['id'],))
  status();print('BATCH_SEARCH_TEST_REACHED_100; history coverage remains partial',flush=True);break
 tick(preferred_lane='keyword')
 time.sleep(1)
 # Pair broad discovery with an actual full-text read, not just index collection.
 tick(preferred_lane='detail')
 time.sleep(1)
else:print('Batch runner deadline; persistent scheduler remains active',flush=True)
