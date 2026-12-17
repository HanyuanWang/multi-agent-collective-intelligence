import json
import pg_store as s
from worker import tick
from fastapi.testclient import TestClient
from api import app
for kw in ['大模型','AI Agent','RSI','AI for Science','具身智能']:s.enqueue('keyword',kw)
with s.db() as c:
 for a in c.execute('SELECT id FROM source_accounts ORDER BY id LIMIT 5').fetchall():s.enqueue('account',a['id'])
for _ in range(10):tick()
client=TestClient(app)
r=client.get('/api/coverage');assert r.status_code==200
report=r.json();assert report['counts']['raw_notes']==0;assert report['counts']['collection_jobs']>=10
assert client.get('/').status_code==200
assert client.get('/api/data/source_accounts').status_code==200
assert client.get('/api/data/not_allowed').status_code==404
(s.ROOT/'runtime'/'pg-acceptance.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False))
