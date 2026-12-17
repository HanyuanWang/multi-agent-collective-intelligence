"""Deterministic weekly planning. Called by the existing shared scheduler.

No network, subprocesses or model calls. All run and plan inserts share one
transaction, so a crash cannot leave paid orphan plans outside the weekly run.
"""
from datetime import datetime,date,time,timedelta,timezone
import hashlib
BJ=timezone(timedelta(hours=8))
MIN_DATE=date(2025,1,1)

def aware(value):
 if isinstance(value,str):value=datetime.fromisoformat(value.replace('Z','+00:00'))
 if value.tzinfo is None:raise ValueError('Schedule timestamps must include timezone')
 return value.astimezone(BJ)

def due_slot(now,enabled_at):
 now=aware(now);enabled=aware(enabled_at)
 monday=now.date()-timedelta(days=now.weekday())
 scheduled=datetime.combine(monday,time(9),BJ)
 # Enabling on Thursday does not trigger an unrequested historical weekly run.
 if scheduled>now or scheduled<enabled:return None
 return scheduled

def incremental_window(now,last_end=None,overlap_days=3,gap_start=None):
 """Inclusive dates: previous complete Beijing week, plus overlap.

 A delayed scheduler must not ingest the partially elapsed current week.
 A stale successful checkpoint extends the lower boundary to retain gaps.
 """
 now=aware(now)
 if not 0<=overlap_days<=7:raise ValueError('Invalid overlap window')
 monday=now.date()-timedelta(days=now.weekday())
 end=monday-timedelta(days=1)
 if end<MIN_DATE:raise ValueError('No completed week in supported collection window')
 start=monday-timedelta(days=7)
 if last_end:
  last=date.fromisoformat(str(last_end)[:10])
  if last>now.date():raise ValueError('Last success cannot be in the future')
  start=min(start,last+timedelta(days=1))
 start=max(MIN_DATE,start-timedelta(days=overlap_days))
 if gap_start:
  gap=date.fromisoformat(str(gap_start)[:10])
  if gap>end:raise ValueError('Unresolved gap starts after target week')
  start=max(MIN_DATE,min(start,gap))
 return start.isoformat(),end.isoformat()


def unresolved_window(conn,whitelist_id,before_week):
 """Keep old uncovered intervals even when a newer narrow query succeeded.

 A later provider-end result may supersede a gap only if it spans the entire
 old interval. Original failed jobs and pagination cursors remain untouched.
 """
 return conn.execute('''SELECT min(g.target_start) gap_start,
  array_agg(DISTINCT g.run_id ORDER BY g.run_id) gap_run_ids
  FROM wechat_agent_business.weekly_source_results g
  JOIN wechat_agent_business.weekly_collection_runs r ON r.run_id=g.run_id
  WHERE g.whitelist_id=%s AND r.week_start<%s
   AND g.collection_status NOT IN ('ALPHA_SUCCESS','YUANBAO_SUCCESS')
   AND NOT EXISTS(SELECT 1 FROM wechat_agent_business.weekly_source_results resolved
    JOIN wechat_agent_business.weekly_collection_runs rr ON rr.run_id=resolved.run_id
    WHERE resolved.whitelist_id=g.whitelist_id AND rr.week_start>r.week_start
     AND rr.week_start<%s AND resolved.collection_status='ALPHA_SUCCESS'
     AND resolved.target_start<=g.target_start AND resolved.target_end>=g.target_end)''',
  (whitelist_id,before_week,before_week)).fetchone()

def stable_id(*parts):return hashlib.sha256('|'.join(str(p) for p in parts).encode()).hexdigest()[:32]

def allocate(sources,budget):
 """Deterministic fair shares; no hidden budget increase for many accounts."""
 if not isinstance(budget,int) or isinstance(budget,bool) or not 1<=budget<=100:raise ValueError('Weekly call budget must be 1..100')
 selected=sources[:budget]
 if not selected:return [],sources
 base,extra=divmod(budget,len(selected))
 return [(s,base+(i<extra)) for i,s in enumerate(selected)],sources[len(selected):]

def plan_week(conn,now,manual=False):
 from psycopg.types.json import Jsonb
 conn.execute("SELECT pg_advisory_xact_lock(hashtext('wechat-investment-weekly'))")
 config=conn.execute("SELECT config FROM wechat_agent_business.agents WHERE agent_id='investment' FOR UPDATE").fetchone()['config'].get('weekly',{})
 if not config.get('enabled'):return {'status':'DISABLED'}
 if not config.get('enabled_at'):raise ValueError('Missing explicit schedule activation timestamp')
 slot=due_slot(now,config['enabled_at'])
 if manual:
  current=aware(now)
  slot=datetime.combine(current.date()-timedelta(days=current.weekday()),time(9),BJ)
 if slot is None:return {'status':'NOT_DUE'}
 week=slot.date()
 existing=conn.execute('SELECT run_id,status FROM wechat_agent_business.weekly_collection_runs WHERE week_start=%s',(week,)).fetchone()
 if existing:return {'status':'ALREADY_PLANNED','run_id':existing['run_id'],'run_status':existing['status']}
 sources=conn.execute("""SELECT COALESCE(s.source_id,'account:'||a.whitelist_id) source_id,a.whitelist_id,w.priority,
  (SELECT max(p.request->>'end_date') FROM wechat_agent_business.collection_plans p
   WHERE p.agent_id='investment' AND p.status='COMPLETED' AND p.request->'account_ids' ? a.whitelist_id) last_end,
  (SELECT max(p.created_at) FROM wechat_agent_business.collection_plans p
   WHERE p.agent_id='investment' AND p.request ? 'weekly_run_id' AND p.request->'account_ids' ? a.whitelist_id) last_weekly_attempt
  FROM wechat_agent_business.whitelist w JOIN alpha_whitelist_accounts a USING(whitelist_id)
  LEFT JOIN wechat_agent_business.investment_sources s USING(whitelist_id)
  WHERE w.agent_id='investment' AND w.enabled AND a.enabled AND a.identity_status='MATCHED'
   AND ((s.enabled AND s.official_identity_status='VERIFIED')
    OR (a.account_type='A' AND (a.identity_evidence->'source_expansion_20261119'->>'status'='MATCHED'
     OR a.identity_evidence->'user_alias_confirmation'->>'method'='USER_CONFIRMED_ALIAS_AND_PROVIDER_ARTICLE_BIZ')))
  ORDER BY last_weekly_attempt NULLS FIRST,w.priority,a.whitelist_id""").fetchall()
 assignments,deferred=allocate(sources,config['call_budget'])
 runid=stable_id('investment-weekly',week);plans=[]
 for source,budget in assignments:
  gap=unresolved_window(conn,source['whitelist_id'],week)
  start,end=incremental_window(now,source['last_end'],config.get('overlap_days',3),gap['gap_start'])
  pid=stable_id(runid,source['source_id'])
  request={'mode':'weekly','start_date':start,'end_date':end,'account_ids':[source['whitelist_id']],
   'max_calls':int(budget),'keyword':'','match_scope':'body','epoch':aware(now).date().isoformat(),
   'weekly_run_id':runid,'investment_source_id':source['source_id'],'call_attribution_version':1,
   'unresolved_prior_run_ids':gap['gap_run_ids'] or []}
  conn.execute("INSERT INTO wechat_agent_business.collection_plans(plan_id,agent_id,request) VALUES(%s,'investment',%s)",(pid,Jsonb(request)))
  plans.append(pid)
 conn.execute('''INSERT INTO wechat_agent_business.weekly_collection_runs(run_id,week_start,scheduled_for,status,plan_ids,call_budget,result)
  VALUES(%s,%s,%s,%s,%s,%s,%s)''',(runid,week,slot,'QUEUED' if plans else 'NO_VERIFIED_SOURCES',Jsonb(plans),config['call_budget'],
   Jsonb({'deferred_source_ids':[s['source_id'] for s in deferred],'account_count':len(plans),'actual_cost':None,'trigger':'MANUAL' if manual else 'SCHEDULED'})))
 from wechat_weekly_sources import register
 register(conn,runid,conn.execute('SELECT plan_id,request FROM wechat_agent_business.collection_plans WHERE plan_id=ANY(%s)',(plans,)).fetchall(),*incremental_window(now,overlap_days=config.get('overlap_days',3)))
 return {'status':'QUEUED' if plans else 'NO_VERIFIED_SOURCES','run_id':runid,'plan_ids':plans,'budget':config['call_budget']}

def refresh_week(conn,run_id):
 from psycopg.types.json import Jsonb
 run=conn.execute('SELECT * FROM wechat_agent_business.weekly_collection_runs WHERE run_id=%s FOR UPDATE',(run_id,)).fetchone()
 if not run:raise ValueError('Unknown weekly run')
 plans=conn.execute('SELECT * FROM wechat_agent_business.collection_plans WHERE plan_id=ANY(%s)',(run['plan_ids'],)).fetchall()
 if len(plans)!=len(run['plan_ids']):raise ValueError('Weekly plan missing; refusing completion')
 from wechat_weekly_sources import refresh
 source_states=refresh(conn,run_id,plans)
 if not plans:return {'status':run['status'],'source_states':[dict(s) for s in source_states]}
 counts={}
 for p in plans:counts[p['status']]=counts.get(p['status'],0)+1
 deferred=(run['result'] or {}).get('deferred_source_ids',[])
 state='RUNNING' if any(s in counts for s in ('QUEUED','RUNNING')) else 'COMPLETED' if set(counts)=={'COMPLETED'} and not deferred else 'PARTIAL'
 if state=='COMPLETED' and any(s['collection_status'] not in ('ALPHA_SUCCESS','YUANBAO_SUCCESS') for s in source_states):state='PARTIAL'
 extraction=conn.execute('''SELECT j.status,count(DISTINCT j.article_id) n FROM wechat_agent_business.business_extraction_jobs j
  JOIN wechat_agent_business.batch_items b ON b.article_id=j.article_id WHERE b.plan_id=ANY(%s) GROUP BY j.status''',(run['plan_ids'],)).fetchall()
 if state=='COMPLETED' and any(x['status']!='COMPLETED' for x in extraction):state='EXTRACTION_PENDING'
 call_rows=conn.execute('SELECT status,count(*) n FROM alphapai_calls WHERE collection_plan_id=ANY(%s) GROUP BY status',(run['plan_ids'],)).fetchall()
 attributed_calls=sum(r['n'] for r in call_rows)
 legacy_successes=sum(p['result'].get('calls',0) for p in plans)
 attribution_complete=all(p['request'].get('call_attribution_version')==1 for p in plans)
 total_calls=attributed_calls if attribution_complete else None
 result={**run['result'],'plan_states':counts,'extraction_states':[dict(x) for x in extraction],'actual_calls':total_calls,'actual_cost':None,'attributed_attempts':attributed_calls,'call_states':[dict(r) for r in call_rows],'attribution_complete':attribution_complete,'legacy_reported_successes':legacy_successes,
  'saved_operations':sum(p['result'].get('saved',0) for p in plans),'updated_operations':sum(p['result'].get('updated',0) for p in plans)}
 result['source_states']=[dict(s) for s in source_states]
 conn.execute('UPDATE wechat_agent_business.weekly_collection_runs SET status=%s,result=%s,updated_at=now() WHERE run_id=%s',(state,Jsonb(result),run_id))
 for p in plans:
  if p['status']=='COMPLETED':
   conn.execute('UPDATE wechat_agent_business.investment_sources SET last_success_at=GREATEST(last_success_at,%s) WHERE source_id=%s',(p['updated_at'],p['request'].get('investment_source_id')))
 return {'status':state,**result}

def resume_week(conn,run_id,now):
 """Allocate only the configured remaining budget; never reset paid cursors."""
 from psycopg.types.json import Jsonb
 from wechat_weekly_sources import enabled_sources,route
 conn.execute("SELECT pg_advisory_xact_lock(hashtext('wechat-investment-weekly'))")
 config=conn.execute("SELECT config FROM wechat_agent_business.agents WHERE agent_id='investment' FOR UPDATE").fetchone()['config'].get('weekly',{})
 if not config.get('enabled'):return {'status':'DISABLED'}
 budget=config['call_budget']
 if not isinstance(budget,int) or isinstance(budget,bool) or not 1<=budget<=100:raise ValueError('Invalid weekly budget')
 run=conn.execute('SELECT * FROM wechat_agent_business.weekly_collection_runs WHERE run_id=%s FOR UPDATE',(run_id,)).fetchone()
 if not run:raise ValueError('Unknown weekly run')
 plans=conn.execute('SELECT * FROM wechat_agent_business.collection_plans WHERE plan_id=ANY(%s) FOR UPDATE',(run['plan_ids'],)).fetchall()
 if any(p['status'] in ('QUEUED','RUNNING') for p in plans):return {'status':'IN_PROGRESS','run_id':run_id}
 calls=conn.execute('SELECT collection_plan_id,count(*) n FROM alphapai_calls WHERE collection_plan_id=ANY(%s) GROUP BY collection_plan_id',(run['plan_ids'],)).fetchall()
 used={r['collection_plan_id']:r['n'] for r in calls}
 if not all(p['request'].get('call_attribution_version')==1 for p in plans):raise ValueError('Legacy call attribution incomplete; manual audit required')
 remaining=budget-sum(used.values())
 if remaining<=0:return {'status':'BUDGET_PAUSED','actual_calls':sum(used.values()),'budget':budget}
 source_rows=conn.execute('SELECT * FROM wechat_agent_business.weekly_source_results WHERE run_id=%s FOR UPDATE',(run_id,)).fetchall()
 by_id={s['whitelist_id']:s for s in enabled_sources(conn)}
 by_plan={p['plan_id']:p for p in plans}
 candidates=[]
 for s in source_rows:
  current=by_id.get(s['whitelist_id'])
  if not current or route(current)[0]!='COLLECTOR_ALPHA':continue
  p=by_plan.get(s['plan_id'])
  if (not p and s['collection_status']=='BUDGET_DEFERRED') or (p and p['status'] in ('BUDGET_PAUSED','CACHE_ONLY_PAUSED')):
   candidates.append((s,p,current))
 candidates.sort(key=lambda x:(x[1] is not None,x[2]['priority'],x[0]['whitelist_id']))
 assignments,_=allocate(candidates,remaining)
 ids=list(run['plan_ids']);changes=[]
 for (s,p,current),allowance in assignments:
  if p:
   request={**p['request'],'max_calls':used.get(p['plan_id'],0)+int(allowance)}
   conn.execute("UPDATE wechat_agent_business.collection_plans SET request=%s,status='QUEUED',attempts=0,error=NULL,updated_at=now() WHERE plan_id=%s",(Jsonb(request),p['plan_id']))
   pid=p['plan_id'];checkpoint=p['checkpoint']
  else:
   pid=stable_id(run_id,s['source_id'])
   request={'mode':'weekly','start_date':str(s['target_start']),'end_date':str(s['target_end']),
    'account_ids':[s['whitelist_id']],'max_calls':int(allowance),'keyword':'','match_scope':'body',
    'epoch':aware(now).date().isoformat(),'weekly_run_id':run_id,'investment_source_id':s['source_id'],'call_attribution_version':1}
   conn.execute("INSERT INTO wechat_agent_business.collection_plans(plan_id,agent_id,request) VALUES(%s,'investment',%s)",(pid,Jsonb(request)))
   ids.append(pid);checkpoint={'account':0,'page':1,'item':0}
  conn.execute("UPDATE wechat_agent_business.weekly_source_results SET plan_id=%s,collection_status='QUEUED',reason=NULL,updated_at=now() WHERE run_id=%s AND whitelist_id=%s",(pid,run_id,s['whitelist_id']))
  changes.append({'plan_id':pid,'account':s['account_name'],'additional_calls':int(allowance),'checkpoint':checkpoint})
 deferred=conn.execute("SELECT source_id FROM wechat_agent_business.weekly_source_results WHERE run_id=%s AND collection_status='BUDGET_DEFERRED'",(run_id,)).fetchall()
 result={**run['result'],'deferred_source_ids':[r['source_id'] for r in deferred],'account_count':len(ids),
  'budget_resumes':list(run['result'].get('budget_resumes',[]))+[{'at':aware(now).isoformat(),'budget':budget,'already_spent':sum(used.values()),'allocations':changes}]}
 conn.execute('UPDATE wechat_agent_business.weekly_collection_runs SET plan_ids=%s,call_budget=%s,result=%s,status=%s,updated_at=now() WHERE run_id=%s',
  (Jsonb(ids),budget,Jsonb(result),'QUEUED' if changes else 'PARTIAL',run_id))
 return {'run_id':run_id,'status':'QUEUED' if changes else 'NO_ELIGIBLE_WORK','budget':budget,'already_spent':sum(used.values()),'new_allocations':changes}

def tick(now=None):
 import wi_db as db
 now=now or datetime.now(BJ)
 with db.connection() as c:
  result=plan_week(c,now)
  active=c.execute("SELECT run_id FROM wechat_agent_business.weekly_collection_runs WHERE status IN ('QUEUED','RUNNING','EXTRACTION_PENDING','PARTIAL') ORDER BY week_start DESC LIMIT 12").fetchall()
  for row in active:refresh_week(c,row['run_id'])
 return result
