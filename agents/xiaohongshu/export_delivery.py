import pg_store as s
import csv,json
from pathlib import Path
from fastapi.encoders import jsonable_encoder
from quality import quality
import pg_store as s
root=s.ROOT/'runtime'/'delivery-live';root.mkdir(exist_ok=True)
d=quality();(root/'quality.json').write_text(json.dumps(jsonable_encoder(d),ensure_ascii=False,indent=2),encoding='utf-8')
with s.db() as c:
 for name,query in {
 'tasks': 'SELECT id,kind,target,range_start,range_end,started_at,finished_at,status,coverage_status,returned_count,unique_count,relevant_count,structured_count,blocked_reason,cursor FROM collection_jobs ORDER BY created_at',
 'sources': 'SELECT id,red_id,nickname,profile_url,identity_status FROM source_accounts ORDER BY nickname',
 'monthly_coverage': 'SELECT * FROM coverage_shards ORDER BY start_at,keyword',
 'notes': "SELECT note_id,original_url,published_at,collected_at,body_status,media_status,payload->>'title' AS title,payload->>'author_nickname' AS author FROM raw_notes ORDER BY collected_at DESC",
 'sectors': 'SELECT * FROM note_analysis ORDER BY extracted_at DESC'
 }.items():
  rows=c.execute(query).fetchall()
  with (root/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
   if rows:
    w=csv.DictWriter(f,fieldnames=rows[0].keys());w.writeheader();w.writerows(rows)
 with (root/'notes_text.jsonl').open('w',encoding='utf-8') as f:
  for r in c.execute('SELECT note_id,payload FROM raw_notes ORDER BY collected_at DESC').fetchall():f.write(json.dumps(jsonable_encoder(r),ensure_ascii=False)+'\n')
(root/'samples20.json').write_text(json.dumps(jsonable_encoder(d['samples']),ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'raw_notes':d['counts']['raw_notes'],'discovery_records':d['counts']['discovery_records'],'unique_discovered':d['unique_discovered'],'raw_observations':d['raw_observations'],'stable_sources':d['stable_profile_sources'],'years':d['years'],'months':d['months'],'sectors':d['sectors'],'executed_keywords':d['attempts']['executed_keywords'],'browser':d['browser']},default=str,ensure_ascii=False))
