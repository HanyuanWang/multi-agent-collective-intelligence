import json
import pg_store as s
from note_identifiers import note_id_from_url
with s.db() as c:
 c.execute('SET TRANSACTION READ ONLY')
 bad=[]
 for row in c.execute('SELECT note_id,original_url FROM raw_notes').fetchall():
  actual=note_id_from_url(row['original_url'])
  if actual and actual!=row['note_id']:
   versions=c.execute("SELECT payload->>'original_url' AS url FROM raw_note_versions WHERE note_id=%s",(row['note_id'],)).fetchall()
   bad.append({'stored':row['note_id'],'actual':actual,'versions':len(versions),'version_note_ids':sorted({note_id_from_url(v['url']) or 'unknown' for v in versions})})
 print(json.dumps({'mismatches':bad},ensure_ascii=False))
