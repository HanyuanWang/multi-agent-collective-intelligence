"""Source management over the existing investment database and shared queue."""
from typing import Literal
from datetime import datetime
from fastapi import APIRouter,HTTPException
from pydantic import BaseModel,Field
from psycopg.types.json import Jsonb
import wi_db as db
import wechat_shared_queue as queue
from wechat_investment_evidence import uid
router=APIRouter(prefix='/api/investment')

@router.get('/sources')
def sources():
 return db.rows('''SELECT s.*,i.name investor_name,a.matched_name,a.identity_status,
 a.biz account_identifier,w.enabled existing_collection_enabled,
 (SELECT max(x.published_at) FROM articles x WHERE x.publisher=a.matched_name) latest_local_article,
 (SELECT count(*) FROM wechat_agent_business.article_financing_classifications f JOIN articles x ON x.id=f.article_id
  WHERE x.publisher=a.matched_name AND f.category IN ('A','B')) financing_article_count
 FROM wechat_agent_business.investment_sources s JOIN wechat_agent_business.investors i USING(investor_id)
 LEFT JOIN alpha_whitelist_accounts a USING(whitelist_id)
 LEFT JOIN wechat_agent_business.whitelist w ON w.whitelist_id=s.whitelist_id AND w.agent_id='investment'
 ORDER BY s.priority,i.name''')

class Candidate(BaseModel):
 name:str=Field(min_length=2,max_length=100)
 account_name:str=Field(default='',max_length=100)
 priority:Literal['P0','P1','P2']='P1'

@router.post('/sources')
def add_source(r:Candidate):
 name=r.name.strip()
 if len(name)<2:raise HTTPException(422,'机构名称不能为空')
 with db.connection() as c:
  c.execute("SELECT pg_advisory_xact_lock(hashtext('investment-source-add'))")
  c.execute('INSERT INTO wechat_agent_business.investors(investor_id,name) VALUES(%s,%s) ON CONFLICT(name) DO NOTHING',(uid('investor',name.casefold()),name))
  iid=c.execute('SELECT investor_id FROM wechat_agent_business.investors WHERE name=%s',(name,)).fetchone()['investor_id']
  old=c.execute('SELECT source_id FROM wechat_agent_business.investment_sources WHERE investor_id=%s LIMIT 1',(iid,)).fetchone()
  if old:return {'source_id':old['source_id'],'created':False}
  sid=uid('source-candidate',iid)
  c.execute("INSERT INTO wechat_agent_business.investment_sources(source_id,investor_id,origin,priority,candidate_account_name) VALUES(%s,%s,'MANUAL_CANDIDATE',%s,%s)",(sid,iid,r.priority,r.account_name.strip() or name))
  return {'source_id':sid,'created':True,'status':'IDENTITY_PENDING'}

class Enable(BaseModel):enabled:bool
@router.post('/sources/{sid}/enabled')
def enable(sid:str,r:Enable):
 with db.connection() as c:
  s=c.execute('SELECT * FROM wechat_agent_business.investment_sources WHERE source_id=%s FOR UPDATE',(sid,)).fetchone()
  if not s:raise HTTPException(404,'来源不存在')
  if r.enabled:
   if s['official_identity_status']!='VERIFIED' or not s['whitelist_id']:raise HTTPException(409,'官方归属尚未核实，不能启用自动采集')
   a=c.execute('SELECT * FROM alpha_whitelist_accounts WHERE whitelist_id=%s',(s['whitelist_id'],)).fetchone()
   if not a or not a['enabled'] or a['identity_status']!='MATCHED':raise HTTPException(409,'共享账号未启用或身份状态不允许采集')
  c.execute('UPDATE wechat_agent_business.investment_sources SET enabled=%s WHERE source_id=%s',(r.enabled,sid))
  if s['whitelist_id']:
   c.execute("UPDATE wechat_agent_business.whitelist SET enabled=%s WHERE agent_id='investment' AND whitelist_id=%s",(r.enabled,s['whitelist_id']))
  c.execute("INSERT INTO wechat_agent_business.source_verification_logs(log_id,source_id,action,result) VALUES(%s,%s,'SET_ENABLED',%s)",(db.uid(),sid,str(r.enabled)))
 return {'enabled':r.enabled}

@router.post('/sources/{sid}/review')
def review(sid:str):
 with db.connection() as c:
  if not c.execute('SELECT 1 FROM wechat_agent_business.investment_sources WHERE source_id=%s',(sid,)).fetchone():raise HTTPException(404,'来源不存在')
  existing=c.execute("SELECT log_id FROM wechat_agent_business.source_verification_logs WHERE source_id=%s AND action='REVIEW_REQUEST' AND result='PENDING'",(sid,)).fetchone()
  if existing:return {'status':'PENDING','review_id':existing['log_id']}
  rid=db.uid()
  c.execute("INSERT INTO wechat_agent_business.source_verification_logs(log_id,source_id,action,result) VALUES(%s,%s,'REVIEW_REQUEST','PENDING')",(rid,sid))
 return {'status':'PENDING','review_id':rid,'message':'已登记复核请求，尚未完成身份核验'}

class History(BaseModel):
 start_date:str='2025-01-01'
 end_date:str=''
 max_calls:int=Field(default=5,ge=1,le=100)
@router.post('/sources/{sid}/history')
def history(sid:str,r:History):
 s=db.one('SELECT * FROM wechat_agent_business.investment_sources WHERE source_id=%s',(sid,))
 if not s:raise HTTPException(404,'来源不存在')
 if not s['enabled'] or s['official_identity_status']!='VERIFIED':raise HTTPException(409,'来源须通过官方归属核验并启用后才能补采')
 try:return queue.submit('investment',{'mode':'history','start_date':r.start_date,'end_date':r.end_date or datetime.now(queue.core.BJ).date().isoformat(),'max_calls':r.max_calls,'account_ids':[s['whitelist_id']]})
 except ValueError as e:raise HTTPException(422,str(e))

@router.get('/evidence-summary')
def summary():
 return {'classifications':db.rows('SELECT category,count(*) n FROM wechat_agent_business.article_financing_classifications GROUP BY category ORDER BY category'),
 'grades':db.rows('SELECT evidence_grade,count(*) n FROM wechat_agent_business.financing_evidence_assessments GROUP BY evidence_grade ORDER BY evidence_grade'),
 'conflicts':db.rows("SELECT * FROM wechat_agent_business.financing_conflicts WHERE status='REVIEW_PENDING'"),
 'basis':'文章分类、证据条数与融资事件是不同口径；来源披露不等于独立核验。'}

@router.post('/sources/discover')
def discover_sources():
 from wechat_investor_discovery import discover
 return discover()

@router.get('/weekly')
def weekly_status():
 config=db.one("SELECT config FROM wechat_agent_business.agents WHERE agent_id='investment'")['config'].get('weekly',{})
 return {'config':config,'runs':db.rows("SELECT * FROM wechat_agent_business.weekly_collection_runs ORDER BY week_start DESC LIMIT 20"),'timezone':'Asia/Shanghai','schedule':'周一09:00'}

@router.get('/weekly-report')
def weekly_evidence_report(week_start:str):
 from wechat_weekly_report import report
 try:return report(week_start)
 except ValueError as exc:raise HTTPException(422,str(exc))

@router.get('/weekly/{run_id}/sources')
def weekly_sources(run_id:str):
 if not db.one('SELECT 1 FROM wechat_agent_business.weekly_collection_runs WHERE run_id=%s',(run_id,)):
  raise HTTPException(404,'周度任务不存在')
 return {'rows':db.rows('SELECT * FROM wechat_agent_business.weekly_source_results WHERE run_id=%s ORDER BY account_name',(run_id,)),
  'basis':'逐来源实际状态；元宝待人工检索不计为已采集，空目录不等于没有发文。'}

@router.post('/weekly/run')
def start_weekly_run():
 from wechat_weekly_schedule import plan_week,resume_week,BJ
 with db.connection() as c:
  result=plan_week(c,datetime.now(BJ),manual=True)
  return resume_week(c,result['run_id'],datetime.now(BJ)) if result['status']=='ALREADY_PLANNED' else result

class YuanbaoResult(BaseModel):
 title:str=Field(min_length=1,max_length=1000)
 source_account:str=Field(min_length=1,max_length=150)
 published_at:str|None=None
 displayed_date:str=Field(default='',max_length=100)
 original_url:str=Field(min_length=1,max_length=3000)
 discovery_url:str=Field(min_length=1,max_length=5000)
 snippet:str=Field(default='',max_length=10000)

class YuanbaoImport(BaseModel):
 whitelist_id:str
 items:list[YuanbaoResult]=Field(min_length=1,max_length=20)

@router.post('/weekly/{run_id}/yuanbao-import')
def import_yuanbao_results(run_id:str,r:YuanbaoImport):
 from wechat_yuanbao_import import import_results
 try:
  with db.connection() as c:return import_results(c,run_id,r.whitelist_id,[i.model_dump() for i in r.items])
 except ValueError as e:raise HTTPException(422,str(e))

@router.get('/weekly/{run_id}/yuanbao-evidence')
def yuanbao_evidence(run_id:str):
 return {'rows':db.rows('SELECT * FROM wechat_agent_business.yuanbao_search_evidence WHERE run_id=%s ORDER BY imported_at,evidence_id',(run_id,)),
  'basis':'搜索结果证据，不计为已采集正文。'}

@router.get('/relationships')
def investment_relationships(company_id:str='',limit:int=100):
 if not 1<=limit<=500:raise HTTPException(422,'无效分页')
 return {'basis':'投资关系证据，未推断本轮融资、金额或融资发生日；投资方和企业归属可能待确认。',
  'rows':db.rows("""SELECT r.*,a.title,a.url,a.publisher,a.published_at,a.integrity_status,
   a.content_hash=r.content_hash current_version,i.name investor_name,ci.name candidate_investor_name
   FROM wechat_agent_business.investment_relationship_evidence r JOIN articles a ON a.id=r.article_id
   LEFT JOIN wechat_agent_business.investors i ON i.investor_id=r.investor_id
   LEFT JOIN wechat_agent_business.investors ci ON ci.investor_id=r.candidate_investor_id
   WHERE (%s='' OR r.company_id=%s) ORDER BY r.created_at DESC LIMIT %s""",(company_id,company_id,limit))}
