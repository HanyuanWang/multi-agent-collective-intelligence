"""Correct unambiguous path-ID mistakes atomically; preserve all rows and evidence."""
import datetime,json,hashlib
import pg_store as s
from psycopg import sql
from psycopg.types.json import Jsonb
from note_identifiers import note_id_from_url

with s.db() as c:
 c.execute("SET lock_timeout='160s'")
 # Wait for requests to finish; never kill or rewrite an in-flight model input.
 c.execute("SELECT pg_advisory_lock(hashtext('xhs_model_review'))")
 c.execute("SELECT pg_advisory_lock(hashtext('xhs_browser_worker'))")
 try:
  rows=[]
  for row in c.execute('SELECT * FROM raw_notes FOR UPDATE').fetchall():
   actual=note_id_from_url(row['original_url'])
   if actual and actual!=row['note_id']:
    versions=c.execute('SELECT * FROM raw_note_versions WHERE note_id=%s',(row['note_id'],)).fetchall()
    version_ids={note_id_from_url(v['payload'].get('original_url','')) for v in versions}
    if version_ids-{actual}:raise RuntimeError('Mixed note versions require manual review; no rows changed')
    if c.execute('SELECT 1 FROM raw_notes WHERE note_id=%s',(actual,)).fetchone():raise RuntimeError('Target note exists; manual merge required')
    queued=c.execute("SELECT id,cursor,task_key FROM collection_jobs WHERE cursor->>'note_id'=%s AND status IN ('queued','retry','blocked','paused')",(row['note_id'],)).fetchall()
    rows.append((row,actual,versions,queued))
  fks=c.execute("""SELECT ns.nspname AS schema,rel.relname AS table,con.conname,
  att.attname AS column,con.condeferrable,con.condeferred,pg_get_constraintdef(con.oid) AS definition
  FROM pg_constraint con JOIN pg_class rel ON rel.oid=con.conrelid JOIN pg_namespace ns ON ns.oid=rel.relnamespace
  JOIN pg_attribute att ON att.attrelid=rel.oid AND att.attnum=con.conkey[1]
  WHERE con.contype='f' AND con.confrelid='raw_notes'::regclass AND array_length(con.conkey,1)=1""").fetchall()
  stamp=datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
  snapshot=s.ROOT/'runtime'/('note-id-before-correction-'+stamp+'.json')
  snapshot.write_text(json.dumps({'rows':rows,'constraints':fks},ensure_ascii=False,default=str,indent=2),encoding='utf-8')
  if rows:
   for fk in fks:c.execute(sql.SQL('ALTER TABLE {}.{} ALTER CONSTRAINT {} DEFERRABLE INITIALLY DEFERRED').format(sql.Identifier(fk['schema']),sql.Identifier(fk['table']),sql.Identifier(fk['conname'])))
   c.execute('SET CONSTRAINTS ALL DEFERRED')
   for row,actual,versions,queued in rows:
    old=row['note_id'];payload=dict(row['payload']);payload['note_id']=actual
    stable={k:payload.get(k) for k in ['note_id','title','body','author_id','published_at','images','media_policy']}
    content_hash=hashlib.sha256(json.dumps(stable,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    c.execute('UPDATE raw_notes SET note_id=%s,payload=%s,content_hash=%s WHERE note_id=%s',(actual,Jsonb(payload),content_hash,old))
    for fk in fks:c.execute(sql.SQL('UPDATE {}.{} SET {}=%s WHERE {}=%s').format(sql.Identifier(fk['schema']),sql.Identifier(fk['table']),sql.Identifier(fk['column']),sql.Identifier(fk['column'])),(actual,old))
    c.execute('INSERT INTO raw_note_versions(note_id,content_hash,payload) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING',(actual,row['content_hash'],Jsonb(row['payload'])))
    c.execute('INSERT INTO note_identifier_corrections(old_note_id,new_note_id,reason,snapshot_path) VALUES(%s,%s,%s,%s)',(old,actual,'Profile-path author ID was mistaken for trailing note ID; all original rows and evidence retained',str(snapshot)))
    for job in queued:
     c.execute("UPDATE collection_jobs SET cursor=jsonb_set(cursor,'{note_id}',to_jsonb(%s::text)),task_key=replace(task_key,%s,%s) WHERE id=%s",(actual,old,actual,job['id']))
   c.execute('SET CONSTRAINTS ALL IMMEDIATE')
   for fk in fks:
    mode='DEFERRABLE INITIALLY '+('DEFERRED' if fk['condeferred'] else 'IMMEDIATE') if fk['condeferrable'] else 'NOT DEFERRABLE'
    c.execute(sql.SQL('ALTER TABLE {}.{} ALTER CONSTRAINT {} '+mode).format(sql.Identifier(fk['schema']),sql.Identifier(fk['table']),sql.Identifier(fk['conname'])))
   c.execute("INSERT INTO job_logs(status,detail) VALUES('note_identifier_corrected',%s)",(json.dumps({'rows':len(rows),'snapshot':str(snapshot),'original_rows_and_evidence_preserved':True}),))
  print(json.dumps({'corrected':len(rows),'snapshot':str(snapshot),'active_requests_interrupted':False},ensure_ascii=False),flush=True)
 finally:
  c.execute("SELECT pg_advisory_unlock(hashtext('xhs_browser_worker'))")
  c.execute("SELECT pg_advisory_unlock(hashtext('xhs_model_review'))")
