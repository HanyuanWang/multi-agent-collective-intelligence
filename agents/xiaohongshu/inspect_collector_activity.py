"""Local database bottleneck diagnostics; never emits connection strings."""
import json
import pg_store as s
from fastapi.encoders import jsonable_encoder
with s.db() as c:
 c.execute('SET TRANSACTION READ ONLY')
 activity=c.execute("SELECT pid,state,wait_event_type,wait_event,round(extract(epoch FROM now()-query_start)) AS seconds,left(query,260) AS query_prefix FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() AND state<>'idle' ORDER BY query_start").fetchall()
 browser=c.execute('SELECT * FROM browser_state WHERE id=1').fetchone()
 attempts=c.execute("SELECT j.kind,a.status,a.started_at FROM job_attempts a JOIN collection_jobs j ON j.id=a.job_id ORDER BY a.started_at DESC LIMIT 5").fetchall()
 print(json.dumps(jsonable_encoder({'activity':activity,'browser':browser,'attempts':attempts}),ensure_ascii=False,indent=2))
