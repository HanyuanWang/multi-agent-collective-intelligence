"""Manual rolling-week jobs, reusing collection_plans and business storage."""
from datetime import date,datetime,timedelta
from psycopg.types.json import Jsonb
from wechat_manual_weekly_policy import window,task_key,BJ
from wechat_weekly_sources import enabled_sources,route

DDL='''CREATE TABLE IF NOT EXISTS wechat_agent_business.manual_weekly_jobs(
 job_id text PRIMARY KEY, start_date date NOT NULL,end_date date NOT NULL,
 status text NOT NULL DEFAULT 'QUEUED',plan_ids jsonb NOT NULL DEFAULT '[]',
 source_snapshot jsonb NOT NULL,baseline jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(start_date,end_date))'''

def create(conn,now,start_date=None,end_date=None,yuanbao_only=False):
 """One transaction and deterministic key; no paid requests on this path."""
 conn.execute("SELECT pg_advisory_xact_lock(hashtext('investment-manual-weekly-create'))")
 dates=window(now)
 if start_date is not None or end_date is not None:
  if not start_date or not end_date:raise ValueError('请选择开始日期和截止日期')
  first,last=date.fromisoformat(str(start_date)),date.fromisoformat(str(end_date))
  if first>last:raise ValueError('开始日期不能晚于截止日期')
  if last>now.astimezone(BJ).date():raise ValueError('截止日期不能晚于今天')
  dates={**dates,'start_date':first.isoformat(),'end_date':last.isoformat(),'date_basis':'用户指定日期范围，Asia/Shanghai，包含开始日与截止日；按文章实际发布时间过滤'}
 jid=task_key(dates['start_date'],dates['end_date'])
 old=conn.execute('SELECT * FROM wechat_agent_business.manual_weekly_jobs WHERE job_id=%s FOR UPDATE',(jid,)).fetchone()
 if old:
  # 元宝检索入口只借用任务容器，绝不重新激活讯兔采集计划（resume 会把暂停/失败的 Alpha 计划重排并继续烧额度）
  if yuanbao_only:return {'job_id':jid,'status':old['status'],'created':False,'plan_ids':old['plan_ids'],'resumed':0}
  resumed=resume(conn,jid,now)
  return {**resumed,'created':False,'plan_ids':old['plan_ids']}
 sources=enabled_sources(conn)
 eligible=[];fallback=[]
 for s in sources:
  provider,status,reason=route(s)
  item={'whitelist_id':s['whitelist_id'],'account_name':s['matched_name'] or s['account_name'],
        'provider':provider,'identity_status':s['identity_status'],'status':status,'reason':reason,
        'allow_unverified_article_fetch':provider=='COLLECTOR_YUANBAO_FALLBACK',
        'search_query':(s['matched_name'] or s['account_name'])+' AI 融资 种子轮 天使轮 Pre-A A轮 '+dates['start_date']+' 至 '+dates['end_date']}
  if provider=='COLLECTOR_ALPHA':eligible.append(item)
  else:fallback.append(item)
 if not eligible and not any(s['provider']=='COLLECTOR_YUANBAO_FALLBACK' for s in fallback):
  raise ValueError('没有可检索或待补采的已启用公众号')
 config=conn.execute("SELECT config->'weekly' config FROM wechat_agent_business.agents WHERE agent_id='investment'").fetchone()['config'] or {}
 limit=config.get('call_budget',0)
 unlimited=config.get('budget_unlimited') is True
 if type(limit) is not int or limit<=0:
  if not yuanbao_only:raise ValueError('未配置有效每周调用预算')
  limit=0
 monday=now.astimezone(BJ).date()-timedelta(days=now.astimezone(BJ).weekday())
 start=datetime.combine(monday,datetime.min.time(),BJ)
 used=conn.execute('''SELECT count(*) n FROM alphapai_calls a JOIN wechat_agent_business.collection_plans p ON p.plan_id=a.collection_plan_id
  WHERE p.agent_id='investment' AND a.started_at>=%s AND a.started_at<%s''',(start,start+timedelta(days=7))).fetchone()['n']
 # Reserve all still-outstanding allowances of existing investment tasks.
 reserved=conn.execute('''SELECT COALESCE(sum(GREATEST(0,COALESCE((p.request->>'max_calls')::int,0)-
  (SELECT count(*) FROM alphapai_calls a WHERE a.collection_plan_id=p.plan_id))),0) n
  FROM wechat_agent_business.collection_plans p WHERE p.agent_id='investment' AND p.status IN ('QUEUED','RUNNING','MANUAL_QUEUED')''').fetchone()['n']
 available=max(0,limit-used-int(reserved));plans=[]
 for i,s in enumerate(eligible):
  pid=task_key(jid,s['whitelist_id']);base,extra=divmod(available,len(eligible));allowance=base+(i<extra)
  request={'mode':'manual_weekly','start_date':dates['start_date'],'end_date':dates['end_date'],
   'account_ids':[s['whitelist_id']],'max_calls':allowance,'keyword':'','match_scope':'body',
   'epoch':dates['end_date'],'manual_weekly_job_id':jid,'call_attribution_version':1,'screening':'AI_FINANCING','budget_unlimited':unlimited}
  state='MANUAL_QUEUED' if (allowance or unlimited) and not yuanbao_only else 'BUDGET_PAUSED'
  conn.execute('INSERT INTO wechat_agent_business.collection_plans(plan_id,agent_id,request,status) VALUES(%s,\'investment\',%s,%s)',(pid,Jsonb(request),state))
  plans.append(pid);s.update(plan_id=pid,status=state)
 baseline={}
 for name,key in [('companies','company_id'),('financing_events','event_id')]:
  baseline[name]=[r[key] for r in conn.execute('SELECT '+key+' FROM wechat_agent_business.'+name).fetchall()]
 status=('QUEUED' if available or unlimited else 'BUDGET_PAUSED') if plans else ('QUEUED' if yuanbao_only else 'PARTIAL')
 snapshot={'sources':eligible+fallback,'window':dates,'call_budget':limit,'already_used':used,'reserved_elsewhere':int(reserved),'allocated':available}
 conn.execute('''INSERT INTO wechat_agent_business.manual_weekly_jobs(job_id,start_date,end_date,status,plan_ids,source_snapshot,baseline)
 VALUES(%s,%s,%s,%s,%s,%s,%s)''',(jid,dates['start_date'],dates['end_date'],status,Jsonb(plans),Jsonb(snapshot),Jsonb(baseline)))
 return {'job_id':jid,'status':status,'created':True,'plan_ids':plans,'source_count':len(eligible),'fallback_count':len(fallback),'window':dates,'allocated_calls':snapshot['allocated']}

def resume(conn,jid,now):
 conn.execute("SELECT pg_advisory_xact_lock(hashtext('investment-manual-weekly-create'))")
 job=conn.execute('SELECT * FROM wechat_agent_business.manual_weekly_jobs WHERE job_id=%s FOR UPDATE',(jid,)).fetchone()
 if not job:raise ValueError('任务不存在')
 plans=conn.execute('SELECT * FROM wechat_agent_business.collection_plans WHERE plan_id=ANY(%s) FOR UPDATE',(job['plan_ids'],)).fetchall()
 if any(p['status'] in ('RUNNING','QUEUED','MANUAL_QUEUED') for p in plans):return {'job_id':jid,'status':'RUNNING','resumed':0}
 limit=conn.execute("SELECT (config->'weekly'->>'call_budget')::int n FROM wechat_agent_business.agents WHERE agent_id='investment'").fetchone()['n']
 unlimited=conn.execute("SELECT config->'weekly'->'budget_unlimited' enabled FROM wechat_agent_business.agents WHERE agent_id='investment'").fetchone()['enabled'] is True
 local=now.astimezone(BJ);monday=local.date()-timedelta(days=local.weekday());start=datetime.combine(monday,datetime.min.time(),BJ)
 used=conn.execute('''SELECT count(*) n FROM alphapai_calls a JOIN wechat_agent_business.collection_plans p ON p.plan_id=a.collection_plan_id
 WHERE p.agent_id='investment' AND a.started_at>=%s AND a.started_at<%s''',(start,start+timedelta(days=7))).fetchone()['n']
 reserved=conn.execute('''SELECT COALESCE(sum(GREATEST(0,COALESCE((p.request->>'max_calls')::int,0)-
 (SELECT count(*) FROM alphapai_calls a WHERE a.collection_plan_id=p.plan_id))),0) n
 FROM wechat_agent_business.collection_plans p WHERE p.agent_id='investment' AND p.status IN ('QUEUED','RUNNING','MANUAL_QUEUED')''').fetchone()['n']
 remaining=max(0,(limit or 0)-used-int(reserved));resumed=0
 # Allocate the entire remainder across eligible unfinished sources.
 candidates=[p for p in sorted(plans,key=lambda x:(x['attempts'],x['plan_id'])) if p['status'] in ('BUDGET_PAUSED','FAILED') and not (p['status']=='FAILED' and p['attempts']>=4)]
 base,extra=divmod(remaining,len(candidates)) if candidates else (0,0)
 for i,p in enumerate(candidates):
  allowance=base+(i<extra)
  if not allowance and not unlimited:continue
  spent=conn.execute('SELECT count(*) n FROM alphapai_calls WHERE collection_plan_id=%s',(p['plan_id'],)).fetchone()['n']
  req={**p['request'],'max_calls':spent+allowance,'budget_unlimited':unlimited}
  conn.execute("UPDATE wechat_agent_business.collection_plans SET request=%s,status='MANUAL_QUEUED',attempts=CASE WHEN status='BUDGET_PAUSED' THEN 0 ELSE attempts END,error=NULL,updated_at=now() WHERE plan_id=%s",(Jsonb(req),p['plan_id']))
  resumed+=1
 status='QUEUED' if resumed else 'BUDGET_PAUSED' if candidates and used>=limit else view(conn,jid)['status']
 conn.execute('UPDATE wechat_agent_business.manual_weekly_jobs SET status=%s,updated_at=now() WHERE job_id=%s',(status,jid))
 return {'job_id':jid,'status':status,'resumed':resumed,'weekly_used':used,'weekly_limit':limit}

def view(conn,jid):
 job=conn.execute('SELECT * FROM wechat_agent_business.manual_weekly_jobs WHERE job_id=%s',(jid,)).fetchone()
 if not job:raise ValueError('任务不存在')
 plans=conn.execute('SELECT plan_id,status,checkpoint,result,error,attempts FROM wechat_agent_business.collection_plans WHERE plan_id=ANY(%s)',(job['plan_ids'],)).fetchall()
 byid={p['plan_id']:p for p in plans};sources=[]
 for source in job['source_snapshot']['sources']:
  p=byid.get(source.get('plan_id'));entry={**source,**(p or {})}
  if p:
   from wechat_weekly_sources import outcome
   outcome_input={**p,'status':'QUEUED' if p['status']=='MANUAL_QUEUED' else p['status']}
   search_state,coverage,reason=outcome(outcome_input)
   entry.update(search_status=search_state,coverage_status=coverage,coverage_reason=reason)
  else:
   browser=entry.get('browser_status','NOT_ATTEMPTED')
   coverage='ARTICLE_COVERAGE_UNCERTAIN' if browser=='SEARCH_PARTIAL' else 'NOT_CHECKED'
   entry.update(search_status=browser,coverage_status=coverage)
  sources.append(entry)
 states=[p['status'] for p in plans]
 status='RUNNING' if 'RUNNING' in states else 'QUEUED' if ('QUEUED' in states or 'MANUAL_QUEUED' in states) else 'BUDGET_PAUSED' if 'BUDGET_PAUSED' in states else 'PARTIAL' if any(s!='COMPLETED' for s in states) else 'COMPLETED'
 if status in ('COMPLETED','PARTIAL') and any(s.get('browser_status') in ('AUTO_QUEUED','AUTO_RUNNING') for s in sources):status='RUNNING'
 if status=='COMPLETED' and any(s['search_status']!='ALPHA_SUCCESS' for s in sources):status='PARTIAL'
 calls=conn.execute('SELECT status,count(*) n,sum(cost) actual_reported_cost FROM alphapai_calls WHERE collection_plan_id=ANY(%s) GROUP BY status',(job['plan_ids'],)).fetchall()
 body=conn.execute('''SELECT a.integrity_status,count(DISTINCT a.id) n FROM wechat_agent_business.batch_items b
 JOIN articles a ON a.id=b.article_id WHERE b.plan_id=ANY(%s) GROUP BY a.integrity_status''',(job['plan_ids'],)).fetchall()
 disposition=conn.execute('SELECT status,count(*) n FROM wechat_agent_business.batch_items WHERE plan_id=ANY(%s) GROUP BY status',(job['plan_ids'],)).fetchall()
 from wechat_manual_weekly_metrics import metrics
 business=metrics(conn,job)
 fallback=conn.execute('''SELECT whitelist_id,match_status,fetch_state,content_status,count(*) n
 FROM wechat_agent_business.yuanbao_search_evidence WHERE manual_job_id=%s
 GROUP BY whitelist_id,match_status,fetch_state,content_status''',(jid,)).fetchall()
 if status in ('COMPLETED','PARTIAL') and any(r['status'] in ('QUEUED','RUNNING','MANUAL_EXTRACT_QUEUED','MANUAL_EXTRACT_RUNNING') for r in business['extraction_states']):status='EXTRACTING'
 if status=='COMPLETED' and any(r['status']!='COMPLETED' for r in business['extraction_states']):status='PARTIAL'
 return {'job_id':jid,'status':status,'start_date':job['start_date'],'end_date':job['end_date'],'source_count':len(plans),
 'searched_sources':sum(bool((s.get('result') or {}).get('cache_pages') or (s.get('result') or {}).get('calls') or s['search_status'] in ('ALPHA_SUCCESS','ALPHA_NO_ARTICLES_UNVERIFIED','SEARCH_PARTIAL')) for s in sources),'sources':sources,'calls':calls,'body_states':body,'article_states':disposition,
 'yuanbao_evidence':fallback,'business':business,'plan_ids':job['plan_ids'],'result_url':'/static/financing-projects.html','date_basis':job['source_snapshot']['window']['date_basis']}
