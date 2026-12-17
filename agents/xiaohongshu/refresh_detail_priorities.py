import datetime,json
import pg_store as s
from psycopg.types.json import Jsonb
from relevance_rules import discovery_priority
with s.db() as c:
 rows=c.execute("""SELECT DISTINCT ON (j.id) j.id,j.cursor,d.title,d.author_id FROM collection_jobs j JOIN discovery_records d ON j.task_key='note:'||d.note_id WHERE j.kind='detail' AND j.status IN ('queued','retry') ORDER BY j.id,d.observed_at DESC""").fetchall()
 directory=s.ROOT/'runtime/source-backups'/datetime.datetime.now().strftime('%Y%m%d-%H%M%S-queued-priority');directory.mkdir(parents=True)
 (directory/'before.json').write_text(json.dumps(rows,ensure_ascii=False,default=str,indent=2),encoding='utf-8')
 for row in rows:
  cursor=dict(row['cursor']);cursor['author_id']=row['author_id'];cursor['research_signal']=discovery_priority(row['title'] or '')
  c.execute("UPDATE collection_jobs SET cursor=%s WHERE id=%s AND status IN ('queued','retry')",(Jsonb(cursor),row['id']))
 c.execute("INSERT INTO job_logs(status,detail) VALUES('detail_priority_refreshed',%s)",(json.dumps({'tasks':len(rows),'snapshot':str(directory),'no_candidates_removed':True}),))
 print(json.dumps({'reprioritized_queued_tasks':len(rows),'snapshot':str(directory)},ensure_ascii=True))