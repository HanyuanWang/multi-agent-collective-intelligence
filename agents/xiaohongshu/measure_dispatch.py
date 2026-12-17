import time,json
import pg_store as s
from worker import choose
p=json.loads((s.ROOT/'throughput-policy.json').read_text(encoding='utf-8'))
with s.db() as c:
 t=time.monotonic();row=choose(c,p,'keyword');elapsed=time.monotonic()-t;c.rollback()
 print(json.dumps({'dispatch_select_seconds':elapsed,'kind':row['kind'] if row else None}),flush=True)
