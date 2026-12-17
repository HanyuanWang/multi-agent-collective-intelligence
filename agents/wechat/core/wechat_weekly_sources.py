"""Per-source weekly routing ledger; browser work is never claimed executed."""
from psycopg.types.json import Jsonb

DDL='''CREATE TABLE IF NOT EXISTS wechat_agent_business.weekly_source_results (
 run_id text NOT NULL REFERENCES wechat_agent_business.weekly_collection_runs(run_id),
 whitelist_id text NOT NULL, source_id text NOT NULL,
 account_name text NOT NULL, account_identifier text,
 collector_provider text NOT NULL, identity_status text NOT NULL,
 alpha_match_status text NOT NULL, yuanbao_match_status text NOT NULL DEFAULT 'NOT_ATTEMPTED',
 collection_status text NOT NULL, coverage_status text NOT NULL DEFAULT 'NOT_CHECKED',
 target_start date NOT NULL, target_end date NOT NULL, plan_id text,
 search_query text, reason text, result jsonb NOT NULL DEFAULT '{}'::jsonb,
 updated_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(run_id,whitelist_id))'''

def enabled_sources(conn):
 return conn.execute('''SELECT w.whitelist_id,w.priority,a.account_name,a.matched_name,a.biz,
 a.enabled account_enabled,a.identity_status,a.identity_evidence,a.account_type,
 s.enabled institution_enabled,s.official_identity_status,
 COALESCE(s.source_id,'account:'||w.whitelist_id) source_id
 FROM wechat_agent_business.whitelist w
 JOIN alpha_whitelist_accounts a USING(whitelist_id)
 LEFT JOIN wechat_agent_business.investment_sources s USING(whitelist_id)
 WHERE w.agent_id='investment' AND w.enabled ORDER BY w.priority,w.whitelist_id''').fetchall()

def route(source):
 evidence=source.get('identity_evidence') or {}
 if evidence.get('investment_expansion_action')=='SKIPPED_BY_USER_20261119':
  return 'NONE','SOURCE_UNAVAILABLE','USER_SKIPPED'
 reviewed=evidence.get('source_expansion_20261119',{}).get('status','MATCHED')
 matched=(source.get('identity_status')=='MATCHED' and source.get('account_enabled')
          and (reviewed=='MATCHED' or evidence.get('user_alias_confirmation')))
 official=(source.get('institution_enabled') and source.get('official_identity_status')=='VERIFIED')
 media=(source.get('account_type')=='A' and (evidence.get('source_expansion_20261119',{}).get('status')=='MATCHED'
         or evidence.get('user_alias_confirmation',{}).get('method')=='USER_CONFIRMED_ALIAS_AND_PROVIDER_ARTICLE_BIZ'))
 fields=evidence.get('investment_field_review') or {}
 field_match=(fields.get('status')=='MATCHED' and fields.get('method')=='USER_AUTHORIZED_ACCOUNT_FIELDS' and fields.get('supplier_id')==source.get('biz') and fields.get('name')==source.get('matched_name') and bool(fields.get('account_id')))
 matched=matched and (official or media or field_match)
 if matched:return 'COLLECTOR_ALPHA','QUEUED',None
 return 'COLLECTOR_YUANBAO_FALLBACK','IDENTITY_PENDING','NORMAL_BROWSER_OR_MANUAL_IMPORT_REQUIRED'

def register(conn,run_id,plans,start,end):
 from wechat_weekly_schedule import unresolved_window
 week=conn.execute('SELECT week_start FROM wechat_agent_business.weekly_collection_runs WHERE run_id=%s',(run_id,)).fetchone()['week_start']
 by_account={p['request']['account_ids'][0]:p for p in plans}
 for s in enabled_sources(conn):
  provider,status,reason=route(s)
  plan=by_account.get(s['whitelist_id'])
  pid=plan['plan_id'] if plan else None
  source_start=plan['request']['start_date'] if plan else start
  if not plan:
   gap=unresolved_window(conn,s['whitelist_id'],week)
   if gap['gap_start']:source_start=min(source_start,str(gap['gap_start']))
  source_end=plan['request']['end_date'] if plan else end
  if provider=='COLLECTOR_ALPHA' and not pid:
   status='BUDGET_DEFERRED';reason='NO_ALLOCATED_CALLS'
  name=s['matched_name'] or s['account_name']
  query=f'{name} AI 融资 种子轮 天使轮 Pre-A A轮 {source_start} 至 {source_end}'
  conn.execute('''INSERT INTO wechat_agent_business.weekly_source_results
   (run_id,whitelist_id,source_id,account_name,account_identifier,collector_provider,
    identity_status,alpha_match_status,collection_status,target_start,target_end,plan_id,search_query,reason)
   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
   (run_id,s['whitelist_id'],s['source_id'],name,s['biz'],provider,s['identity_status'],
    s['identity_status'],status,source_start,source_end,pid,query,reason))

def outcome(plan):
 status=plan['status'];result=plan.get('result') or {};error=plan.get('error') or ''
 if status in ('QUEUED','RUNNING'):return status,'NOT_CHECKED',None
 if any(x in status+' '+error for x in ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED','ACCESS_RESTRICTED')):
  return 'ACCESS_RESTRICTED','ARTICLE_COVERAGE_UNCERTAIN',status
 if status=='COMPLETED':
  if result.get('returned',0)==0:
   return 'ALPHA_NO_ARTICLES_UNVERIFIED','ARTICLE_COVERAGE_UNCERTAIN','EMPTY_PROVIDER_RESULT_NOT_PROOF_OF_NO_PUBLICATION'
  return 'ALPHA_SUCCESS','PROVIDER_RETURNED_END_NOT_INDEPENDENT_FULL_COVERAGE',None
 if status in ('BUDGET_PAUSED','PAUSED'):
  return 'ALPHA_PARTIAL','ARTICLE_COVERAGE_UNCERTAIN',status
 return 'SOURCE_UNAVAILABLE','ARTICLE_COVERAGE_UNCERTAIN',status

def refresh(conn,run_id,plans):
 for p in plans:
  status,coverage,reason=outcome(p)
  conn.execute('''UPDATE wechat_agent_business.weekly_source_results SET collection_status=%s,
   coverage_status=%s,reason=%s,result=COALESCE(result,'{}'::jsonb)||%s,updated_at=now() WHERE run_id=%s AND plan_id=%s''',
   (status,coverage,reason,Jsonb({'provider_result':p.get('result') or {},'checkpoint':p.get('checkpoint') or {}}),run_id,p['plan_id']))
 # Browser evidence remains distinct from Alpha pagination. Never erase search
 # provenance or infer complete weekly coverage from one matched article.
 available=conn.execute("SELECT to_regclass('wechat_agent_business.yuanbao_search_evidence') relation").fetchone()
 if available['relation']:
  summaries=conn.execute('''SELECT whitelist_id,count(*) evidence_records,
   count(DISTINCT article_id) FILTER(WHERE match_status='MATCHED' AND fetch_state='COMPLETED') matched_articles,
   count(DISTINCT article_id) FILTER(WHERE match_status='MATCHED' AND fetch_state='COMPLETED' AND content_status='FULL_TEXT') full_text_articles,
   count(DISTINCT article_id) FILTER(WHERE match_status='MATCHED' AND fetch_state='COMPLETED' AND content_status='PARTIAL_TEXT') partial_text_articles,
   count(*) FILTER(WHERE match_status!='MATCHED' OR fetch_state!='COMPLETED') unresolved_records
   FROM wechat_agent_business.yuanbao_search_evidence WHERE run_id=%s GROUP BY whitelist_id''',(run_id,)).fetchall()
  for row in summaries:
   summary=dict(row);wid=summary.pop('whitelist_id')
   conn.execute('''UPDATE wechat_agent_business.weekly_source_results
    SET result=COALESCE(result,'{}'::jsonb)||%s,
     yuanbao_match_status=CASE WHEN %s>0 THEN 'MATCHED' ELSE yuanbao_match_status END,
     collection_status=CASE WHEN collector_provider='COLLECTOR_YUANBAO_FALLBACK'
      AND collection_status!='IDENTITY_PENDING' AND %s>0 THEN 'YUANBAO_PARTIAL' ELSE collection_status END,
     updated_at=now() WHERE run_id=%s AND whitelist_id=%s''',
    (Jsonb({'yuanbao_result':summary}),summary['matched_articles'],summary['matched_articles'],run_id,wid))
 return conn.execute('''SELECT collection_status,count(*) n FROM wechat_agent_business.weekly_source_results
  WHERE run_id=%s GROUP BY collection_status''',(run_id,)).fetchall()
