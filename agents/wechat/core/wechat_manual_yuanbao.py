import hashlib
from wechat_yuanbao_import import classify
DDL="""ALTER TABLE wechat_agent_business.yuanbao_search_evidence ALTER COLUMN run_id DROP NOT NULL;
ALTER TABLE wechat_agent_business.yuanbao_search_evidence ADD COLUMN IF NOT EXISTS manual_job_id text REFERENCES wechat_agent_business.manual_weekly_jobs(job_id);
CREATE UNIQUE INDEX IF NOT EXISTS yuanbao_manual_job_article ON wechat_agent_business.yuanbao_search_evidence(manual_job_id,whitelist_id,canonical_url) WHERE manual_job_id IS NOT NULL;"""

def source_for(conn,job_id,whitelist_id):
 job=conn.execute('SELECT * FROM wechat_agent_business.manual_weekly_jobs WHERE job_id=%s FOR UPDATE',(job_id,)).fetchone()
 if not job:return None
 source=next((s for s in job['source_snapshot']['sources'] if s['whitelist_id']==whitelist_id),None)
 if not source:return None
 if source.get('provider')=='COLLECTOR_YUANBAO_FALLBACK':source={**source,'allow_unverified_article_fetch':True}
 if source.get('provider')=='COLLECTOR_YUANBAO_FALLBACK':source={**source,'allow_unverified_article_fetch':True}
 account=conn.execute("SELECT a.biz,a.identity_status,a.enabled,w.enabled scope_enabled FROM alpha_whitelist_accounts a JOIN wechat_agent_business.whitelist w USING(whitelist_id) WHERE w.agent_id='investment' AND a.whitelist_id=%s",(whitelist_id,)).fetchone()
 if not account or not account['scope_enabled']:raise ValueError('该来源当前未启用')
 return {**source,'account_identifier':account['biz'],'identity_status':account['identity_status'],'collection_status':source['status'],'target_start':job['start_date'],'target_end':job['end_date']}

def import_results(conn,run_id,whitelist_id,items):
 source=source_for(conn,run_id,whitelist_id)
 if not source:raise ValueError('该账号不属于本周任务启用白名单')
 if not 1<=len(items)<=20:raise ValueError('每批导入1至20条')
 prepared=[]
 for item in items:
  if not item['title'].strip():raise ValueError('文章标题不能为空')
  canonical,status,reason=classify(source,item)
  eid=hashlib.sha256((run_id+'|'+whitelist_id+'|'+canonical).encode()).hexdigest()[:32]
  prepared.append((item,canonical,status,reason,eid))
 inserted=0;rows=[]
 batch_id=hashlib.sha256((run_id+'|'+whitelist_id+'|'+ '|'.join(sorted(p[1] for p in prepared))).encode()).hexdigest()[:32]
 for item,canonical,status,reason,eid in prepared:
  added=conn.execute('''INSERT INTO wechat_agent_business.yuanbao_search_evidence
   (evidence_id,manual_job_id,whitelist_id,title,source_account,published_at,displayed_date,original_url,
    canonical_url,discovery_url,snippet,match_status,reason)
   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING evidence_id''',
   (eid,run_id,whitelist_id,item['title'],item['source_account'],item.get('published_at'),item.get('displayed_date'),
    item['original_url'],canonical,item['discovery_url'],item.get('snippet',''),status,reason)).fetchone()
  inserted+=bool(added)
  if added:
   conn.execute('UPDATE wechat_agent_business.yuanbao_search_evidence SET batch_id=%s WHERE evidence_id=%s',(batch_id,eid))
  rows.append(dict(conn.execute('SELECT evidence_id,match_status,reason,content_status FROM wechat_agent_business.yuanbao_search_evidence WHERE evidence_id=%s',(eid,)).fetchone()))
 return {'imported':inserted,'existing':len(items)-inserted,'batch_id':batch_id,'corpus_articles_added':0,'full_text':0,'rows':rows}
