import json,urllib.request
from browser_cdp import CDP,BASE
import pg_store as s
with s.db() as c:
 print(json.dumps(c.execute("SELECT j.kind,a.status,count(*) AS n,round(avg(extract(epoch from (coalesce(a.finished_at,now())-a.started_at)))) AS seconds FROM job_attempts a JOIN collection_jobs j ON j.id=a.job_id GROUP BY 1,2 ORDER BY 1,2").fetchall(),default=str,ensure_ascii=False))
 print(json.dumps(c.execute("SELECT j.target,a.error FROM job_attempts a JOIN collection_jobs j ON j.id=a.job_id WHERE a.error IS NOT NULL ORDER BY a.started_at DESC LIMIT 8").fetchall(),default=str,ensure_ascii=False))
with urllib.request.urlopen(BASE+'/json/list') as r:tabs=json.load(r)
for tab in tabs:
 if '/search_result' not in tab.get('url',''):continue
 c=CDP(tab)
 try:print(json.dumps(c.evaluate("({url:location.href,cards:document.querySelectorAll('section.note-item').length,visible:document.querySelector('main')?.innerText?.slice(0,350)||document.body.innerText.slice(0,350)})"),ensure_ascii=False))
 finally:c.ws.close()
