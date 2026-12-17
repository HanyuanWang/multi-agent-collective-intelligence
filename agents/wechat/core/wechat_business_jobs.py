"""Post-batch extraction queue. Shared raw articles remain authoritative."""
import json
import wi_db as db
from psycopg.types.json import Jsonb
from wi_channels import sanitize

def batch_ready(items):
 return all(i['status']!='DISCOVERED' for i in items)

def enqueue_batch(plan_id,request_key):
 with db.connection() as c:
  items=c.execute('SELECT article_id,status FROM wechat_agent_business.batch_items WHERE plan_id=%s AND request_key=%s',(plan_id,request_key)).fetchall()
  if not batch_ready(items):raise ValueError('BODY_BATCH_INCOMPLETE')
  ids=sorted({i['article_id'] for i in items if i['article_id'] and i['status']!='KEYWORD_NOT_MATCHED'})
  for aid in ids:
   c.execute('''INSERT INTO wechat_agent_business.business_extraction_jobs(article_id,content_hash,batch_key)
    SELECT id,content_hash,%s FROM articles WHERE id=%s
    ON CONFLICT(article_id) DO UPDATE SET content_hash=excluded.content_hash,batch_key=excluded.batch_key,
    status='QUEUED',attempts=0,error=NULL,checkpoint='{}',updated_at=now()
    WHERE wechat_agent_business.business_extraction_jobs.content_hash!=excluded.content_hash''',(request_key,aid))
 return {'batch_items':len(items),'eligible_articles':len(ids)}

def next_state(attempts,success,version_current=True):
 if not version_current:return 'QUEUED'
 if success:return 'COMPLETED'
 return 'REVIEW_REQUIRED' if attempts>=3 else 'FAILED'

def process_one(manual=False):
 queued,running,failed=('MANUAL_EXTRACT_QUEUED','MANUAL_EXTRACT_RUNNING','MANUAL_EXTRACT_FAILED') if manual else ('QUEUED','RUNNING','FAILED')
 # The session lock spans all separately committed legacy extractor writes.
 # A crashed worker loses this lock, so its unfinished job can be replayed.
 with db.connection() as guard:
  if not guard.execute("SELECT pg_try_advisory_lock(hashtext('wechat-business-extractor')) ok").fetchone()['ok']:return {'status':'BUSY'}
  try:
   with db.connection() as c:
    c.execute("UPDATE wechat_agent_business.business_extraction_jobs SET status=CASE WHEN attempts>=3 THEN 'REVIEW_REQUIRED' ELSE %s END WHERE status=%s",(queued,running))
    job=c.execute('''UPDATE wechat_agent_business.business_extraction_jobs SET status=%s,attempts=attempts+1,updated_at=now()
     WHERE article_id=(SELECT article_id FROM wechat_agent_business.business_extraction_jobs
      WHERE status IN (%s,%s) AND attempts<3 ORDER BY (SELECT a.collected_at FROM articles a WHERE a.id=business_extraction_jobs.article_id) DESC NULLS LAST,updated_at LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *''',(running,queued,failed)).fetchone()
   if not job:return {'status':'IDLE'}
   try:
    from wechat_business_extract import analyze,persist
    from wechat_investment_evidence import classify,VERSION,backfill
    row=db.one('SELECT * FROM articles WHERE id=%s',(job['article_id'],))
    if row['content_hash']!=job['content_hash']:
     db.one("UPDATE wechat_agent_business.business_extraction_jobs SET content_hash=%s,status=%s,attempts=0,checkpoint='{}',updated_at=now() WHERE article_id=%s RETURNING article_id",(row['content_hash'],queued,job['article_id']))
     return {'status':'VERSION_CHANGED','article_id':job['article_id']}
    result=analyze(row,investment_only=manual)
    if not manual:
     persist(row,result)
    classification=classify(row['title'],(row['document'] or {}).get('markdown',''),row.get('publisher',''))
    if manual:
     if classification['category']!='A' and result['investment']:
      result['investment']['events']=[]
     persist(row,result,investment_only=True)
    with db.connection() as c:
     # Lock the version while committing the extraction checkpoint.
     current=c.execute('SELECT content_hash FROM articles WHERE id=%s FOR SHARE',(row['id'],)).fetchone()['content_hash']
     if current!=row['content_hash']:
      c.execute("UPDATE wechat_agent_business.business_extraction_jobs SET content_hash=%s,status=%s,attempts=0,checkpoint='{}',updated_at=now() WHERE article_id=%s",(current,queued,row['id']))
      return {'status':'VERSION_CHANGED','article_id':row['id']}
     c.execute('''INSERT INTO wechat_agent_business.article_financing_classifications(article_id,content_hash,category,labels,reasons,extraction_method)
      VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(article_id) DO UPDATE SET content_hash=excluded.content_hash,
      category=excluded.category,labels=excluded.labels,reasons=excluded.reasons,extraction_method=excluded.extraction_method,classified_at=now()''',
      (row['id'],row['content_hash'],classification['category'],Jsonb(classification['labels']),Jsonb(classification['reasons']),VERSION))
     evidence_report=backfill([row['id']],connection=c)
     c.execute("UPDATE wechat_agent_business.business_extraction_jobs SET status='COMPLETED',checkpoint=%s,error=NULL,updated_at=now() WHERE article_id=%s AND content_hash=%s",
      (Jsonb({'category':classification['category'],'method':VERSION,'business_status':result['status'],'evidence_processing':evidence_report}),row['id'],row['content_hash']))
    return {'status':'COMPLETED','article_id':row['id']}
   except Exception as exc:
    status='REVIEW_REQUIRED' if job['attempts']>=3 else failed
    db.one('UPDATE wechat_agent_business.business_extraction_jobs SET status=%s,error=%s,updated_at=now() WHERE article_id=%s RETURNING article_id',(status,sanitize(str(exc))[:700],job['article_id']))
    return {'status':status,'article_id':job['article_id']}
  finally:guard.execute("SELECT pg_advisory_unlock(hashtext('wechat-business-extractor'))")
