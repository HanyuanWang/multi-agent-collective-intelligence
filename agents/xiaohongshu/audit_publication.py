import uuid,json
import pg_store as s
from psycopg.types.json import Jsonb
with s.db() as c:
 corrected=0
 for row in c.execute("SELECT n.note_id,n.published_at,n.payload FROM raw_notes n WHERE n.published_at IS NOT NULL AND n.payload->>'date_display' LIKE '%%编辑%%'").fetchall():
  # If the new published metadata independently supports the date, do not discard it.
  independent=c.execute("SELECT 1 FROM publication_evidence WHERE note_id=%s AND precision IN ('timestamp','day') AND locator NOT LIKE '.note-content .date%%'",(row['note_id'],)).fetchone()
  if independent:continue
  p=row['payload'];c.execute("INSERT INTO publication_evidence(id,note_id,raw_value,locator,precision,source_url) VALUES(%s,%s,%s,'legacy_date_display','modified_only',%s) ON CONFLICT DO NOTHING",(uuid.uuid4(),row['note_id'],p['date_display'],p['original_url']))
  c.execute('INSERT INTO raw_note_versions(note_id,content_hash,payload) SELECT note_id,content_hash,payload FROM raw_notes WHERE note_id=%s ON CONFLICT DO NOTHING',(row['note_id'],))
  c.execute('UPDATE raw_notes SET published_at=NULL WHERE note_id=%s',(row['note_id'],))
  c.execute("INSERT INTO note_scope(note_id,status,reason) VALUES(%s,'date_unknown','编辑日期不是首次发布时间；旧解析值保留在原始payload与版本中') ON CONFLICT(note_id) DO UPDATE SET status=excluded.status,reason=excluded.reason",(row['note_id'],));corrected+=1
 print('Corrected edited-date interpretations:',corrected)
