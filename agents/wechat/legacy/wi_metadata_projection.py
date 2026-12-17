"""Audited correction of derived article metadata; immutable content evidence is never rewritten."""
from __future__ import annotations
import argparse,hashlib,json,re,sys
from datetime import datetime,timezone,date
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
from wi_industry_store import CURRENT,digest
from wi_reference_index import index_document
VERSION='metadata-projection-evidence-1'
FIELDS={'title','author','published_at'}
def _write(path,value):
 with path.open('x',encoding='utf-8') as f:json.dump(value,f,ensure_ascii=False,indent=2,default=str)
def validate_record(record,article):
 if article['id']!=record['article_id'] or article['version']!=record['article_version']:raise ValueError('Article identity/version changed')
 if article['content_hash']!=record['content_hash'] or digest(article['document'])!=record['article_document_sha256']:raise ValueError('Immutable document mismatch')
 changes=record.get('new_values') or {}
 if not changes or set(changes)-FIELDS:raise ValueError('Only explicit metadata fields may be corrected')
 if any(not isinstance(v,str) or not v.strip() for v in changes.values()):raise ValueError('Empty/inferred metadata prohibited')
 if 'published_at' in changes:date.fromisoformat(changes['published_at'])
 evidence=record.get('evidence') or {}
 if evidence.get('source_url')!=article['url']:raise ValueError('Evidence must identify the actual article URL')
 quote=evidence.get('exact_quote') or ''
 if not isinstance(quote,str) or not quote or len(quote)>2000:raise ValueError('Exact original metadata quote required')
 paragraphs=article['document'].get('paragraphs') or []
 found=next((p for p in paragraphs if isinstance(p,dict) and str(p.get('id'))==str(evidence.get('paragraph_id'))),None)
 if not found or quote not in str(found.get('text','')):raise ValueError('Metadata evidence is not in the immutable paragraph')
 if 'published_at' in changes:
  numbers=re.findall(r'(20[0-9]{2})[年/-](\d{1,2})[月/-](\d{1,2})',quote)
  dates={f'{int(y):04d}-{int(m):02d}-{int(d):02d}' for y,m,d in numbers}
  if changes['published_at'][:10] not in dates:raise ValueError('Corrected day absent from explicit evidence')
 for field in ('title','author'):
  if field in changes and changes[field] not in quote:raise ValueError('Corrected metadata absent from original evidence')
 if not record.get('reason'):raise ValueError('Correction reason required')
 return changes
def apply_packet(packet_path,output_root,execute=False):
 packet_path=Path(packet_path).resolve();output_root=Path(output_root).resolve()
 if not output_root.is_relative_to(ROOT.resolve()):raise ValueError('Correction audit output must remain in the existing D project')
 packet=json.loads(packet_path.read_text('utf-8-sig'));records=packet.get('records') or []
 if not 1<=len(records)<=500:raise ValueError('Bounded packet of 1..500 records required')
 ids=[r['article_id'] for r in records]
 if len(set(ids))!=len(ids):raise ValueError('One correction per article per packet required')
 out=output_root/('metadata-projection-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
 out.mkdir(parents=True,exist_ok=False);packet_hash=hashlib.sha256(packet_path.read_bytes()).hexdigest()
 previous=db.one("SELECT id,status,counts FROM quality_runs WHERE parameters->>'metadata_projection_packet_hash'=%s AND status='COMPLETED' ORDER BY finished_at DESC LIMIT 1",(packet_hash,))
 if previous:
  receipt={'status':'IDEMPOTENT_REPLAY','quality_run_id':previous['id'],'packet_hash':packet_hash,'changes_applied':0,'previous_counts':previous['counts']}
  _write(out/'receipt.json',receipt);return {**receipt,'receipt_path':str(out/'receipt.json')}
 preimages=[]
 with db.connection() as c:
  c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
  c.execute("SET LOCAL lock_timeout='3s'");c.execute("SET LOCAL statement_timeout='20s'")
  articles={a['id']:a for a in c.execute('SELECT * FROM articles WHERE id=ANY(%s)',(ids,)).fetchall()}
  document_rows=c.execute(CURRENT+'SELECT * FROM current WHERE source_article_id=ANY(%s)',(ids,)).fetchall()
  version_rows=c.execute('SELECT * FROM article_versions WHERE article_id=ANY(%s) ORDER BY article_id,version',(ids,)).fetchall()
  review_rows=c.execute('SELECT * FROM reference_field_reviews WHERE article_id=ANY(%s) ORDER BY article_id,id',(ids,)).fetchall()
  for record in records:
   article=articles.get(record['article_id'])
   if not article:raise ValueError('Article missing')
   validate_record(record,article)
   docs=[d for d in document_rows if d['source_article_id']==article['id'] and d['source_version']==article['version']]
   versions=[v for v in version_rows if v['article_id']==article['id']]
   reviews=[v for v in review_rows if v['article_id']==article['id']]
   preimages.append({'article':article,'documents':docs,'versions_sha256':digest(versions),'reviews_sha256':digest(reviews),'review_count':len(reviews)})
 _write(out/'preimages.json',preimages)
 receipt={'status':'READY','packet_hash':packet_hash,'records':len(records),'changes_applied':0,'network_requests':0,'new_articles':0,'new_bodies':0,
          'evidence_versions_changed':0,'verification_statuses_changed':0,'details':[]}
 if execute:
  rid=db.uid()
  with db.connection() as c:
   c.execute("SET LOCAL lock_timeout='3s'");c.execute("SET LOCAL statement_timeout='20s'");c.execute("SET LOCAL transaction_timeout='90s'")
   c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('metadata-projection:'+packet_hash,))
   if c.execute("SELECT id FROM quality_runs WHERE parameters->>'metadata_projection_packet_hash'=%s AND status='COMPLETED'",(packet_hash,)).fetchone():raise ValueError('Concurrent replay; repeat after current importer finishes')
   c.execute("INSERT INTO quality_runs(id,status,agent_version,window_start,window_end,parameters) VALUES(%s,'RUNNING',%s,'2025-01-01',now(),%s)",
      (rid,VERSION,db.Jsonb({'purpose':'anchor_preserving_metadata_projection','metadata_projection_packet_hash':packet_hash,'source_path':str(packet_path),'preimage_path':str(out/'preimages.json')})))
   for record,pre in zip(records,preimages):
    article=c.execute('SELECT * FROM articles WHERE id=%s FOR UPDATE',(record['article_id'],)).fetchone()
    if digest(article)!=digest(pre['article']):raise ValueError('Article changed after preflight')
    changes=validate_record(record,article);count=0
    def audit(kind,record_id,field,old,new):
     nonlocal count
     if old==new:return
     c.execute("""INSERT INTO quality_corrections(id,run_id,record_type,raw_record_id,field,old_value,new_value,reason,evidence_ids,agent_version,status)
       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'APPLIED')""",
       (db.uid(),rid,kind,record_id,field,db.Jsonb(old),db.Jsonb(new),record['reason'],db.Jsonb([record['evidence']]),VERSION))
     count+=1
    if 'title' in changes:
     audit('article_metadata_projection',article['id'],'title',article['title'],changes['title'])
     c.execute('UPDATE articles SET title=%s,last_checked_at=now() WHERE id=%s',(changes['title'],article['id']))
    if 'published_at' in changes:
     audit('article_metadata_projection',article['id'],'published_at',article['published_at'],changes['published_at'])
     c.execute('UPDATE articles SET published_at=%s,last_checked_at=now() WHERE id=%s',(changes['published_at'],article['id']))
    for old in pre['documents']:
     row=c.execute('SELECT * FROM research_documents WHERE id=%s FOR UPDATE',(old['id'],)).fetchone()
     if digest(row)!=digest(old):raise ValueError('Research projection changed after preflight')
     for field,new in changes.items():audit('research_metadata_projection',row['id'],field,row.get(field),new)
     updated={**row,**changes}
     text='\n\n'.join(dict.fromkeys([updated['title'],str(updated.get('author') or ''),str(updated.get('published_at') or ''),row.get('search_text') or '']))
     revised=c.execute('UPDATE research_documents SET title=%s,author=%s,published_at=%s,search_text=%s WHERE id=%s RETURNING *',
       (updated['title'],updated.get('author',''),updated.get('published_at'),text,row['id'])).fetchone()
     index_document(revised,c)
    versions=c.execute('SELECT * FROM article_versions WHERE article_id=%s ORDER BY version',(article['id'],)).fetchall()
    reviews=c.execute('SELECT * FROM reference_field_reviews WHERE article_id=%s ORDER BY id',(article['id'],)).fetchall()
    after=c.execute('SELECT * FROM articles WHERE id=%s',(article['id'],)).fetchone()
    if digest(versions)!=pre['versions_sha256'] or digest(reviews)!=pre['reviews_sha256']:raise ValueError('Immutable history or reviews changed')
    if any(after[k]!=article[k] for k in ('document','version','content_hash','integrity_status','analysis_allowed')):raise ValueError('Body evidence changed')
    receipt['changes_applied']+=count
    receipt['details'].append({'article_id':article['id'],'version':article['version'],'old_values':{k:article.get(k) for k in changes},'new_values':changes,
          'audit_rows':count,'versions_unchanged':True,'field_reviews_unchanged':True,'field_review_count':pre['review_count']})
   c.execute("UPDATE quality_runs SET status='COMPLETED',counts=%s,finished_at=now() WHERE id=%s",
       (db.Jsonb({'articles':len(records),'metadata_correction_rows':receipt['changes_applied'],'new_articles':0,'new_bodies':0}),rid))
   receipt.update(status='APPLIED',quality_run_id=rid)
 _write(out/'receipt.json',receipt)
 return {**receipt,'receipt_path':str(out/'receipt.json')}
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('packet',type=Path);p.add_argument('--output',type=Path,required=True);p.add_argument('--execute',action='store_true')
 a=p.parse_args();result=apply_packet(a.packet,a.output,a.execute)
 print(json.dumps({k:v for k,v in result.items() if k!='details'},ensure_ascii=False))
if __name__=='__main__':main()

