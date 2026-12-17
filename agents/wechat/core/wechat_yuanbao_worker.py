"""Normal HTTP body fetch for imported results; no automated Yuanbao search."""
import re
import wi_db as db
from psycopg.types.json import Jsonb
from wi_channels import sanitize
from wi_collection_ui import body_admission_reason
from wechat_yuanbao_import import classify

DDL='''ALTER TABLE wechat_agent_business.yuanbao_search_evidence
 ADD COLUMN IF NOT EXISTS batch_id text,
 ADD COLUMN IF NOT EXISTS fetch_state text NOT NULL DEFAULT 'QUEUED',
 ADD COLUMN IF NOT EXISTS attempts integer NOT NULL DEFAULT 0,
 ADD COLUMN IF NOT EXISTS next_attempt_at timestamptz NOT NULL DEFAULT now(),
 ADD COLUMN IF NOT EXISTS fetched_at timestamptz,
 ADD COLUMN IF NOT EXISTS extraction_queued boolean NOT NULL DEFAULT false'''
HOLD={'AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED','ACCESS_RESTRICTED'}

def normalized(value):return re.sub(r'\W','',value or '').casefold()

def content_status(article):
 body=(article.get('document') or article).get('markdown','')
 if body_admission_reason(article.get('title',''),body):return 'TITLE_ONLY'
 return 'FULL_TEXT' if article.get('integrity_status') in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL') else 'PARTIAL_TEXT'

def fetch_body(account,job,saver=None,reader=None):
 if saver is None:
  from wechat_yuanbao_body_browser import save_from_search
  saver=save_from_search
 if reader is None:reader=lambda aid:db.one('SELECT * FROM articles WHERE id=%s',(aid,))
 item={'title':job['title'],'account_name':job['source_account'],'published_at':str(job['published_at']),
  'original_url':job['original_url'],'discovery_url':job.get('discovery_url',''),'provider_article_id':job['evidence_id'],'body':''}
 result=saver(account,item,str(job['published_at']),str(job['published_at']),'yuanbao-evidence:'+job['evidence_id'])
 aid=result.get('article_id')
 if not aid:return {**result,'content_status':'ACCESS_RESTRICTED' if result['status'] in HOLD else 'FETCH_FAILED'}
 article=reader(aid)
 if normalized(article['title'])!=normalized(job['title']) or normalized(article['publisher'])!=normalized(job['source_account']):
  return {'status':'MATCH_UNCERTAIN','error':'库中标题或来源与导入证据不一致','content_status':'TITLE_ONLY'}
 quality=content_status(article)
 if quality=='TITLE_ONLY':return {'status':'FETCH_FAILED','error':'返回文章没有可用正文','content_status':quality}
 return {'status':'COMPLETED','article_id':aid,'content_status':quality}

def finalize_batch(conn,batch_id):
 if not batch_id:return
 rows=conn.execute('SELECT * FROM wechat_agent_business.yuanbao_search_evidence WHERE batch_id=%s FOR UPDATE',(batch_id,)).fetchall()
 if any(r['match_status']=='BODY_PENDING' and r['fetch_state'] in ('QUEUED','RUNNING','RETRY_WAIT') for r in rows):return
 for r in rows:
  if not r['article_id'] or r['extraction_queued']:continue
  conn.execute('''INSERT INTO wechat_agent_business.business_extraction_jobs(article_id,content_hash,batch_key,status)
   SELECT id,content_hash,%s,%s FROM articles WHERE id=%s ON CONFLICT(article_id) DO UPDATE SET
   content_hash=excluded.content_hash,batch_key=excluded.batch_key,status=excluded.status,attempts=0,error=NULL,
   checkpoint='{}',updated_at=now() WHERE wechat_agent_business.business_extraction_jobs.content_hash!=excluded.content_hash''',
   ('yuanbao:'+batch_id,'MANUAL_EXTRACT_QUEUED' if r.get('manual_job_id') else 'QUEUED',r['article_id']))
  conn.execute('UPDATE wechat_agent_business.yuanbao_search_evidence SET extraction_queued=true WHERE evidence_id=%s',(r['evidence_id'],))

def process_one():
 with db.connection() as guard:
  if not guard.execute("SELECT pg_try_advisory_lock(hashtext('wechat-yuanbao-body')) ok").fetchone()['ok']:return {'status':'BUSY'}
  try:
   with db.connection() as c:
    c.execute("UPDATE wechat_agent_business.yuanbao_search_evidence SET fetch_state=CASE WHEN attempts>=3 THEN 'REVIEW_REQUIRED' ELSE 'QUEUED' END WHERE fetch_state='RUNNING'")
    job=c.execute('''UPDATE wechat_agent_business.yuanbao_search_evidence SET fetch_state='RUNNING',attempts=attempts+1
     WHERE evidence_id=(SELECT evidence_id FROM wechat_agent_business.yuanbao_search_evidence
      WHERE match_status='BODY_PENDING' AND fetch_state IN ('QUEUED','RETRY_WAIT') AND attempts<3
      AND next_attempt_at<=now() ORDER BY imported_at,evidence_id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *''').fetchone()
   if not job:
    with db.connection() as c:
     batches=c.execute('''SELECT DISTINCT batch_id FROM wechat_agent_business.yuanbao_search_evidence
      WHERE article_id IS NOT NULL AND NOT extraction_queued AND batch_id IS NOT NULL LIMIT 20''').fetchall()
     for b in batches:finalize_batch(c,b['batch_id'])
    return {'status':'IDLE'}
   aid=None;status='FETCH_FAILED';reason=None;quality='FETCH_FAILED'
   try:
    account=db.one('''SELECT a.*,w.enabled investment_enabled FROM alpha_whitelist_accounts a
     JOIN wechat_agent_business.whitelist w USING(whitelist_id)
     WHERE w.agent_id='investment' AND a.whitelist_id=%s''',(job['whitelist_id'],))
    if job.get('manual_job_id'):
     from wechat_manual_yuanbao import source_for
     with db.connection() as conn:source=source_for(conn,job['manual_job_id'],job['whitelist_id'])
    else:
     source=db.one('SELECT * FROM wechat_agent_business.weekly_source_results WHERE run_id=%s AND whitelist_id=%s',(job['run_id'],job['whitelist_id']))
    fallback=bool(source)
    if not account or not account['investment_enabled'] or (not account['enabled'] and not fallback):
     status='SOURCE_UNAVAILABLE';reason='当前来源已停用'
    else:
     evidence=account.get('identity_evidence') or {}
     if not fallback and (account['identity_status']!='MATCHED' or (evidence.get('source_expansion_20261119',{}).get('status','MATCHED')!='MATCHED' and not evidence.get('user_alias_confirmation'))):
      status='IDENTITY_PENDING';reason='当前身份核验状态已改变'
     else:
      if fallback:
       account={**account,'matched_name':source['account_name'],'require_publisher':True,'identity_evidence':{**evidence,'identity_policy':'NAME_ONLY'}}
      current={**source,'account_name':account['matched_name'],'account_identifier':account['biz'],'identity_status':account['identity_status']}
      _,status,reason=classify(current,job)
      if status=='BODY_PENDING':
       outcome=fetch_body(account,job)
       status=outcome['status'];reason=outcome.get('error');aid=outcome.get('article_id');quality=outcome['content_status']
   except Exception as exc:reason=sanitize(str(exc))[:700];status='FETCH_FAILED'
   if status in HOLD:quality='ACCESS_RESTRICTED'
   state='RETRY_WAIT' if status=='FETCH_FAILED' and job['attempts']<3 else status
   with db.connection() as c:
    c.execute('''UPDATE wechat_agent_business.yuanbao_search_evidence SET fetch_state=%s,reason=%s,
     content_status=%s,article_id=%s,match_status=CASE WHEN %s='COMPLETED' THEN 'MATCHED' ELSE match_status END,
     fetched_at=now(),next_attempt_at=now()+interval '10 minutes' WHERE evidence_id=%s''',
     (state,reason,quality,aid,state,job['evidence_id']))
    if state=='COMPLETED' and aid:
     from wechat_corpus_membership import attach
     attach(c,aid)
    finalize_batch(c,job['batch_id'])
   return {'status':state,'evidence_id':job['evidence_id'],'article_id':aid,'content_status':quality}
  finally:guard.execute("SELECT pg_advisory_unlock(hashtext('wechat-yuanbao-body'))")
