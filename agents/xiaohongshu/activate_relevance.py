import json
import pg_store as s
from relevance_rules import discovery_priority
from psycopg.types.json import Jsonb
from source_selection import refresh_sources
from model_worker import maintenance
with s.db() as c:
 c.execute("UPDATE daily_schedules SET enabled=false WHERE kind='account' AND target IN(SELECT id FROM source_accounts WHERE research_status='unreviewed')")
 for j in c.execute("SELECT j.id,j.cursor,d.title FROM collection_jobs j JOIN discovery_records d ON j.task_key='note:'||d.note_id WHERE j.kind='detail' AND j.status IN ('queued','retry')").fetchall():
  cur=j['cursor'];cur['research_signal']=discovery_priority(j['title'] or '');c.execute('UPDATE collection_jobs SET cursor=%s WHERE id=%s',(Jsonb(cur),j['id']))
 for r in c.execute('SELECT note_id,published_at,payload FROM raw_notes').fetchall():
  if r['published_at'] and r['published_at'].year<2025:c.execute("INSERT INTO note_scope(note_id,status,reason) VALUES(%s,'outside_scope','公开日期早于2025-01-01，保留原始资料不计目标范围') ON CONFLICT(note_id) DO UPDATE SET status=excluded.status,reason=excluded.reason",(r['note_id'],))
print('Source accounts reviewed:',refresh_sources());maintenance()
with s.db() as c:
 print(json.dumps({'review':c.execute('SELECT category,model_status,count(*) AS n FROM note_analysis GROUP BY 1,2').fetchall(),'sources':c.execute('SELECT research_status,count(*) AS n FROM source_accounts GROUP BY 1').fetchall(),'claims':c.execute('SELECT kind,count(*) AS n FROM structured_claims GROUP BY 1').fetchall()},default=str,ensure_ascii=False))
