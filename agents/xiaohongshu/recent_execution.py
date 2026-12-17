import json
import pg_store as s
with s.db() as c:
 print(json.dumps(c.execute("SELECT j.kind,a.status,count(*) AS n,round(avg(extract(epoch from(coalesce(a.finished_at,now())-a.started_at)))) AS seconds FROM job_attempts a JOIN collection_jobs j ON j.id=a.job_id WHERE a.started_at>now()-interval '10 minutes' GROUP BY 1,2").fetchall(),default=str,ensure_ascii=True))
 print(json.dumps(c.execute("SELECT j.kind,j.target,a.status,a.error FROM job_attempts a JOIN collection_jobs j ON j.id=a.job_id ORDER BY a.started_at DESC LIMIT 12").fetchall(),default=str,ensure_ascii=True))
