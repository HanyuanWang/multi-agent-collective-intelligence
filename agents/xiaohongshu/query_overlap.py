"""Observed search-result overlap, distinct from planned semantic query groups."""
import hashlib,json
import pg_store as s

def audit():
 with s.db() as c:
  rows=c.execute("SELECT j.id,j.target,array_agg(DISTINCT d.note_id ORDER BY d.note_id) AS ids FROM collection_jobs j JOIN discovery_records d ON d.job_id=j.id WHERE j.kind='keyword' AND j.status='partial' GROUP BY j.id,j.target ORDER BY j.started_at").fetchall()
  sets=[]
  for r in rows:
   ids=set(r['ids']);near=None;score=0
   for prev,pids in sets:
    ratio=len(ids&pids)/len(ids|pids) if ids|pids else 0
    if ratio>score:near=prev;score=ratio
   signature=hashlib.sha256('|'.join(sorted(ids)).encode()).hexdigest()
   c.execute('INSERT INTO query_result_fingerprints(job_id,target,fingerprint,unique_notes,nearest_job,nearest_jaccard) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(job_id) DO UPDATE SET nearest_jaccard=excluded.nearest_jaccard',(r['id'],r['target'],signature,len(ids),near,score))
   sets.append((r['id'],ids))
  report=c.execute('SELECT count(*) AS tested_result_sets,count(DISTINCT fingerprint) AS distinct_result_sets,count(*) FILTER(WHERE nearest_jaccard>=0.9) AS near_duplicates FROM query_result_fingerprints').fetchone()
  print(json.dumps(report,ensure_ascii=False),flush=True)
  (s.ROOT/'runtime'/'query-overlap.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
if __name__=='__main__':audit()
