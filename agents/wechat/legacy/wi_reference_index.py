"""Incremental Unicode term index in the existing PostgreSQL schema."""
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import hashlib,json,re,time
from datetime import datetime,timezone
import wi_db as db
VERSION='unicode-bigram-reference-1'

def terms(text):
    output=set()
    for chunk in re.findall(r'[a-z0-9][a-z0-9_-]*|[\u4e00-\u9fff]+',str(text).casefold()):
        if re.match('[a-z0-9]',chunk):output.add(chunk)
        elif len(chunk)==1:output.add(chunk)
        else:output.update(chunk[i:i+2] for i in range(len(chunk)-1))
    return sorted(output)

def index_document(row,conn):
    text=row.get('search_text') or ''
    conn.execute('''INSERT INTO reference_term_index(document_id,source_hash,search_text_sha256,terms,projection_version)
      VALUES(%s,%s,%s,%s,%s) ON CONFLICT(document_id) DO UPDATE
      SET source_hash=EXCLUDED.source_hash,search_text_sha256=EXCLUDED.search_text_sha256,
      terms=EXCLUDED.terms,projection_version=EXCLUDED.projection_version,indexed_at=now()''',
      (row['id'],row['source_hash'],hashlib.sha256(text.encode('utf-8')).hexdigest(),terms(text),VERSION))

def backfill(batch_size=100):
    run_id=db.uid()
    db.one("INSERT INTO reference_index_runs(run_id,status) VALUES(%s,'RUNNING') RETURNING run_id",(run_id,))
    cursor='';processed=0;began=time.monotonic()
    try:
        while True:
            with db.connection() as c:
                c.execute("SET LOCAL statement_timeout='30s'")
                rows=c.execute('''WITH latest AS MATERIALIZED (
                  SELECT DISTINCT ON(identity_key) id FROM research_documents ORDER BY identity_key,revision DESC)
                  SELECT d.id,d.source_hash,d.search_text FROM research_documents d JOIN latest ON latest.id=d.id
                  WHERE d.id>%s AND NOT EXISTS(SELECT 1 FROM reference_term_index i WHERE i.document_id=d.id
                    AND i.source_hash=d.source_hash AND i.projection_version=%s)
                  ORDER BY d.id LIMIT %s''',(cursor,VERSION,batch_size)).fetchall()
                if not rows:break
                for row in rows:index_document(row,c)
                cursor=rows[-1]['id'];processed+=len(rows)
                c.execute('UPDATE reference_index_runs SET checkpoint=%s,processed=%s,updated_at=now() WHERE run_id=%s',
                          (cursor,processed,run_id))
            if processed%1000==0:print(json.dumps({'run_id':run_id,'indexed':processed,'seconds':round(time.monotonic()-began,1)}),flush=True)
        db.one("UPDATE reference_index_runs SET status='COMPLETED',updated_at=now() WHERE run_id=%s RETURNING run_id",(run_id,))
        result={'run_id':run_id,'status':'COMPLETED','processed':processed,'seconds':round(time.monotonic()-began,3)}
        folder=ROOT/'acceptance/reference-retrieval-20261108'
        with (folder/('term-index-'+run_id+'.json')).open('x',encoding='utf-8') as f:json.dump(result,f,indent=2)
        return result
    except Exception as exc:
        db.one("UPDATE reference_index_runs SET status='FAILED',error=%s,updated_at=now() WHERE run_id=%s RETURNING run_id",(type(exc).__name__,run_id))
        raise

if __name__=='__main__':
    print(json.dumps(backfill(),ensure_ascii=False))
