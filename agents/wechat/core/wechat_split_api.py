"""Per-agent HTTP endpoints over a shared original article corpus."""
import os,json,re
from datetime import datetime
from fastapi import APIRouter,HTTPException
from pydantic import BaseModel,Field
import wi_db as db
import wechat_shared_queue as queue
from collection_dashboard_api import category
AGENT=os.environ.get('WECHAT_AGENT_ID','research')
assert AGENT in ('investment','research')
router=APIRouter(prefix='/api/split')

def present(r):
 r['payload']=r['request'];v=r['result']
 v.update(new_articles=v.get('saved',0),existing_articles=v.get('existing',0),
          updated_articles=v.get('updated',0),provider_bodies=v.get('saved',0)+v.get('updated',0),skipped_no_body=v.get('no_body',0),
          filtered=v.get('source_filtered',0)+v.get('business_filtered',0))
 return r

def account_rows():
 return db.rows("""SELECT a.whitelist_id,a.account_name,a.matched_name,
 CASE WHEN w.agent_id='investment' AND a.identity_evidence->>'investment_expansion_action'='SKIPPED_BY_USER_20261119' THEN 'USER_SKIPPED'
 WHEN w.agent_id='investment' AND a.identity_evidence ? 'user_alias_confirmation' THEN a.identity_status
 WHEN w.agent_id='investment' THEN COALESCE(a.identity_evidence->'source_expansion_20261119'->>'status',a.identity_status)
 ELSE a.identity_status END AS identity_status,
 w.enabled,a.enabled AS source_enabled,w.priority,a.account_type,NULL::timestamptz last_success_at,
 (SELECT count(*) FROM wechat_agent_business.article_memberships m JOIN articles x ON x.id=m.article_id WHERE m.agent_id=w.agent_id AND x.publisher=a.matched_name) article_count
 FROM wechat_agent_business.whitelist w JOIN alpha_whitelist_accounts a USING(whitelist_id)
 WHERE w.agent_id=%s ORDER BY w.priority,a.account_name""",(AGENT,))
def runs():
 rows=db.rows('SELECT plan_id AS id,* FROM wechat_agent_business.collection_plans WHERE agent_id=%s ORDER BY created_at DESC LIMIT 50',(AGENT,))
 for r in rows:present(r)
 return rows
def get_plan(pid):
 row=db.one('SELECT plan_id AS id,* FROM wechat_agent_business.collection_plans WHERE plan_id=%s AND agent_id=%s',(pid,AGENT))
 if not row:raise HTTPException(404,'当前Agent没有该任务')
 return present(row)

@router.get('/state')
def state():return {'agent_id':AGENT,'accounts':account_rows(),'runs':runs(),'today':datetime.now(queue.core.BJ).date().isoformat(),'daily_call_budget':queue.core.alpha.BUDGET,'worker_alive':queue.shared_alive(),'worker_error':None}

@router.get('/worker-runtime')
def worker_runtime():return queue.runtime_status()

class Collect(BaseModel):
 mode:str='keyword'
 keyword:str=Field(default='',max_length=100)
 account_ids:list[str]=Field(default_factory=list,max_length=100)
 start_date:str=''
 end_date:str=''
 match_scope:str='body'
 max_calls:int=Field(default=10,ge=1,le=100)
 cache_only:bool=False

@router.post('/runs')
def submit(request:Collect):
 try:
  row=queue.submit(AGENT,request.model_dump());return {'id':row['plan_id'],'status':'QUEUED'}
 except (ValueError,KeyError) as e:raise HTTPException(422,str(e))

@router.post('/runs/{pid}/resume')
def resume(pid:str):
 with db.connection() as c:
  manual=c.execute("SELECT request FROM wechat_agent_business.collection_plans WHERE plan_id=%s AND agent_id=%s",(pid,AGENT)).fetchone()
  if manual and manual['request'].get('mode')=='manual_weekly':
   from wechat_manual_weekly_jobs import resume as resume_manual,BJ
   result=resume_manual(c,manual['request']['manual_weekly_job_id'],datetime.now(BJ))
   return {'id':pid,**result}
  r=c.execute('SELECT status,attempts FROM wechat_agent_business.collection_plans WHERE plan_id=%s AND agent_id=%s FOR UPDATE',(pid,AGENT)).fetchone()
  if not r:raise HTTPException(404,'当前Agent没有该任务')
  if r['status'] not in ('BUDGET_PAUSED','FAILED'):raise HTTPException(409,'先解决授权、额度或限流；仅预算暂停及普通失败可恢复')
  if r['status']=='FAILED' and r['attempts']>=4:raise HTTPException(409,'已达到失败重试上限')
  # A normal budget boundary is not a failed attempt. Preserve page/item while
  # granting a new bounded run; otherwise four pages permanently block history.
  c.execute("UPDATE wechat_agent_business.collection_plans SET attempts=CASE WHEN status='BUDGET_PAUSED' THEN 0 ELSE attempts END,status='QUEUED',error=NULL,updated_at=now() WHERE plan_id=%s",(pid,))
 return {'id':pid}

class Enable(BaseModel):
 account_ids:list[str]=Field(min_length=1,max_length=100)
 enabled:bool
@router.post('/accounts/enabled')
def enable(r:Enable):
 rows={a['whitelist_id']:a for a in account_rows()}
 if any(i not in rows or (r.enabled and (rows[i]['identity_status']!='MATCHED' or not rows[i]['source_enabled'])) for i in r.account_ids):raise HTTPException(422,'只能启用当前Agent已匹配且共享来源未停用的账号')
 with db.connection() as c:c.execute('UPDATE wechat_agent_business.whitelist SET enabled=%s WHERE agent_id=%s AND whitelist_id=ANY(%s)',(r.enabled,AGENT,r.account_ids))
 return {'updated':len(set(r.account_ids))}

def articles(q='',limit=100,offset=0,topic='',direction='',source='',start_date='',end_date='',status=''):
 for value in (start_date,end_date):
  if value:
   try:datetime.strptime(value,'%Y-%m-%d')
   except ValueError:raise HTTPException(422,'日期格式须为 YYYY-MM-DD')
 if start_date and end_date and start_date>end_date:raise HTTPException(422,'开始日期不能晚于结束日期')
 rows=db.rows("""SELECT a.id,a.title,a.publisher,a.published_at,a.collected_at,a.url,a.integrity_status,a.source_kind,a.version,a.analysis_allowed,
 (SELECT j.status FROM wechat_agent_business.business_extraction_jobs j WHERE j.article_id=a.id) financing_processing_status,
 (SELECT j.checkpoint->>'category' FROM wechat_agent_business.business_extraction_jobs j WHERE j.article_id=a.id) financing_category,
 (SELECT COALESCE(jsonb_agg(DISTINCT jsonb_build_object('id',e.company_id,'name',c.standard_name)),'[]') FROM wechat_agent_business.financing_evidence f JOIN wechat_agent_business.financing_events e ON e.event_id=f.event_id JOIN wechat_agent_business.companies c ON c.company_id=e.company_id WHERE f.article_id=a.id) financing_companies,
 length(a.document->>'markdown') body_chars,a.document->'metadata'->>'completeness' completeness,
 (SELECT COALESCE(jsonb_agg(jsonb_build_object('topic',t->>'topic')),'[]'::jsonb)
 FROM jsonb_array_elements(COALESCE(r.extraction->'topics','[]'::jsonb)) t) topics
 FROM articles a JOIN wechat_agent_business.article_memberships m ON m.article_id=a.id
 LEFT JOIN wechat_agent_business.research_extractions r ON r.article_id=a.id
 WHERE m.agent_id=%s AND (%s='' OR a.title ILIKE %s OR a.document->>'markdown' ILIKE %s OR a.publisher ILIKE %s OR a.url ILIKE %s)
 AND (%s='' OR a.integrity_status=%s)
 AND (%s='' OR a.publisher=%s)
 AND (%s='' OR left(a.published_at::text,10)>=%s)
 AND (%s='' OR left(a.published_at::text,10)<=%s)
 AND (%s='' OR EXISTS(SELECT 1 FROM jsonb_array_elements(COALESCE(r.extraction->'topics','[]'::jsonb)) t WHERE t->>'topic' ILIKE %s))
 AND (%s='' OR EXISTS(SELECT 1 FROM jsonb_array_elements(COALESCE(r.extraction->'technology_routes','[]'::jsonb)) route WHERE route->>'quote' ILIKE %s))
 ORDER BY a.collected_at DESC NULLS LAST,a.id LIMIT %s OFFSET %s""",(AGENT,q,'%'+q+'%','%'+q+'%','%'+q+'%','%'+q+'%',status,status,source,source,start_date,start_date,end_date,end_date,topic,'%'+topic+'%',direction,'%'+direction+'%',min(limit,200),offset))
 for a in rows:a['body_category']=category(a)
 return rows
@router.get('/articles')
def search(q:str='',limit:int=50,offset:int=0,topic:str='',direction:str='',source:str='',start_date:str='',end_date:str='',status:str=''):
 if not 1<=limit<=200 or offset<0:raise HTTPException(422,'Invalid pagination')
 return articles(q,limit,offset,topic,direction,source,start_date,end_date,status)
@router.get('/articles/{aid}')
def article(aid:str):
 r=db.one('SELECT a.* FROM articles a JOIN wechat_agent_business.article_memberships m ON m.article_id=a.id WHERE a.id=%s AND m.agent_id=%s',(aid,AGENT))
 if not r:raise HTTPException(404,'当前Agent未关联该文章')
 return r
@router.get('/dashboard')
def dashboard():return {'agent_id':AGENT,'accounts':account_rows(),'articles':articles(),'errors':[r for r in runs() if r['status'] in ('FAILED','AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED')],'article_limit':100,'count_basis':'本Agent关联的共享原文；不是全库文章数。'}
@router.get('/runs/{pid}/view')
def run_view(pid:str):
 r=get_plan(pid)
 batches=db.rows("""SELECT b.request_key AS id,s.arguments->>'sourceName' account,(s.arguments->>'pageNum')::int page,
 count(*) planned,count(*) links,count(*) FILTER(WHERE b.article_id IS NOT NULL) saved,
 count(*) FILTER(WHERE b.status!='DISCOVERED') processed,
 count(*) FILTER(WHERE b.status='KEYWORD_NOT_MATCHED') filtered,
 count(*) FILTER(WHERE b.article_id IS NULL AND b.status NOT IN ('DISCOVERED','SOURCE_MISMATCH','OUT_OF_RANGE','KEYWORD_NOT_MATCHED')) failed
 FROM wechat_agent_business.batch_items b JOIN wechat_agent_business.shared_requests s USING(request_key)
 WHERE b.plan_id=%s GROUP BY b.request_key,s.arguments ORDER BY account,page""",(pid,))
 ar=db.rows("SELECT DISTINCT a.id,a.title,a.publisher,a.url,a.published_at,a.integrity_status,length(a.document->>'markdown') body_chars,a.document->'metadata'->>'completeness' completeness FROM articles a JOIN wechat_agent_business.batch_items b ON b.article_id=a.id WHERE b.plan_id=%s",(pid,))
 for a in ar:a['body_category']=category(a)
 byid={a['id']:a for a in ar}
 itemrows=db.rows('SELECT request_key,article_id,status FROM wechat_agent_business.batch_items WHERE plan_id=%s',(pid,))
 for b in batches:
  values=[byid[x['article_id']]['body_category'] for x in itemrows if x['request_key']==b['id'] and x['article_id'] in byid]
  reasons={}
  for x in itemrows:
   if x['request_key']==b['id']:reasons[x['status']]=reasons.get(x['status'],0)+1
  b['dispositions']=reasons
  b.update(capacity=20,full=values.count('full'),partial=values.count('partial'),unconfirmed=values.count('unconfirmed'),restricted=values.count('restricted')+sum(reasons.get(k,0) for k in ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED','ACCESS_PAGE')),status='已处理' if b['processed']==b['planned'] else '处理中',yuanbao='未自动执行',provider_body='按逐条结果记录')
 failed_items=db.rows('SELECT provider_article_id,metadata,status,error FROM wechat_agent_business.batch_items WHERE plan_id=%s AND article_id IS NULL ORDER BY updated_at LIMIT 200',(pid,))
 return {'run':r,'articles':ar,'failed_items':failed_items,
  'batches':batches,'stats':{'discovered':sum(b['links'] for b in batches),'saved_unique':len(ar),'new':r['result'].get('saved',0),'full':sum(a['body_category']=='full' for a in ar),'exceptions':sum(b['failed'] for b in batches)},'batch_basis':'目录先持久化，再处理每页最多20篇正文；未命中关键词不表示原文保存失败。'}

@router.get('/companies')
def companies(q:str='',scope:str='china',track:str=''):
 if AGENT!='investment':raise HTTPException(404,'仅创投Agent提供')
 if scope not in ('china','pending','foreign','all'):raise HTTPException(422,'Invalid geography scope')
 geo={'china':'CHINA_REPORTED','pending':'IDENTITY_PENDING','foreign':'FOREIGN_REPORTED','all':''}[scope]
 return db.rows("""SELECT c.*,(SELECT count(*) FROM wechat_agent_business.financing_events e WHERE e.company_id=c.company_id AND e.verification_status='SOURCE_REPORTED') event_count
 FROM wechat_agent_business.companies c WHERE c.verification_status='SOURCE_REPORTED'
 AND (c.standard_name ILIKE %s OR c.product ILIKE %s OR c.team ILIKE %s OR c.ai_track ILIKE %s)
 AND (%s='' OR c.ai_track ILIKE %s)
 AND (%s='' OR COALESCE(c.profile->>'geography_status','IDENTITY_PENDING')=%s) ORDER BY c.standard_name LIMIT 200""",(*(['%'+q+'%']*4),track,'%'+track+'%',geo,geo))

@router.get('/overview')
def overview():
 counts=db.one("""SELECT count(*) articles,count(*) FILTER(WHERE a.integrity_status IN ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL')) text_complete
 FROM articles a JOIN wechat_agent_business.article_memberships m ON m.article_id=a.id WHERE m.agent_id=%s""",(AGENT,))
 groups=db.rows("""SELECT COALESCE(profile->>'geography_status','IDENTITY_PENDING') status,count(*) n
 FROM wechat_agent_business.companies WHERE verification_status='SOURCE_REPORTED' GROUP BY 1""") if AGENT=='investment' else []
 topics=db.rows("""SELECT t->>'topic' topic,count(*) n FROM wechat_agent_business.research_extractions,
 jsonb_array_elements(extraction->'topics') t GROUP BY 1 ORDER BY n DESC LIMIT 20""") if AGENT=='research' else []
 investment={}
 if AGENT=='investment':
  investment['track_groups']=db.rows("SELECT ai_track,count(*) companies FROM wechat_agent_business.companies WHERE verification_status='SOURCE_REPORTED' AND profile->>'geography_status'='CHINA_REPORTED' AND ai_track IS NOT NULL GROUP BY ai_track ORDER BY ai_track")
  investment['recent_events']=db.rows("""SELECT e.*,c.standard_name FROM wechat_agent_business.financing_events e
   JOIN wechat_agent_business.companies c USING(company_id) WHERE e.verification_status='SOURCE_REPORTED'
   AND c.verification_status='SOURCE_REPORTED' AND c.profile->>'geography_status'='CHINA_REPORTED'
   ORDER BY e.announcement_date DESC NULLS LAST LIMIT 20""")
  investment['early_events']=[e for e in investment['recent_events'] if re.search(r'种子|天使|Pre[- ]?A|^A',e['round'] or '',re.I)]
  investment['missing_fields']=db.one("""SELECT count(*) companies,count(*) FILTER(WHERE product IS NULL OR product='') product_pending,
   count(*) FILTER(WHERE team IS NULL OR team='') team_pending,count(*) FILTER(WHERE ai_track IS NULL OR ai_track='') track_pending
   FROM wechat_agent_business.companies WHERE verification_status='SOURCE_REPORTED' AND profile->>'geography_status'='CHINA_REPORTED'""")
  investment['daily_source_articles']=db.rows("""SELECT (a.collected_at AT TIME ZONE 'Asia/Shanghai')::date AS "day",count(DISTINCT a.id) articles
   FROM articles a JOIN wechat_agent_business.financing_evidence f ON f.article_id=a.id
   JOIN wechat_agent_business.financing_events e USING(event_id) JOIN wechat_agent_business.companies c USING(company_id)
   WHERE e.verification_status='SOURCE_REPORTED' AND c.verification_status='SOURCE_REPORTED' AND c.profile->>'geography_status'='CHINA_REPORTED'
   GROUP BY 1 ORDER BY 1 DESC LIMIT 14""")
  investment['investors']=db.rows("""SELECT i.name,ci.role,c.standard_name,e.round,e.announcement_date
   FROM (SELECT * FROM wechat_agent_business.company_investors WHERE entity_status=$$NAMED_ENTITY$$) ci JOIN wechat_agent_business.investors i USING(investor_id)
   JOIN wechat_agent_business.financing_events e USING(event_id) JOIN wechat_agent_business.companies c ON c.company_id=ci.company_id
   WHERE e.verification_status='SOURCE_REPORTED' AND c.verification_status='SOURCE_REPORTED' AND c.profile->>'geography_status'='CHINA_REPORTED'
   ORDER BY e.announcement_date DESC NULLS LAST LIMIT 30""")
 return {'agent_id':AGENT,'counts':counts,'geography':groups,'topics':topics,'investment':investment,'recent_articles':articles(limit=10),
 'companies':companies(scope='china') if AGENT=='investment' else [],'basis':'本Agent关联的公众号原文；正文完整性、来源披露和独立核验分开统计。'}
@router.get('/companies/{cid}')
def company(cid:str):
 if AGENT!='investment':raise HTTPException(404,'仅创投Agent提供')
 c=db.one('SELECT * FROM wechat_agent_business.companies WHERE company_id=%s',(cid,))
 if not c:raise HTTPException(404,'企业不存在')
 c['profile_evidence']=db.rows("SELECT p.*,a.title,a.url FROM wechat_agent_business.company_profile_evidence p JOIN articles a ON a.id=p.article_id WHERE p.company_id=%s ORDER BY p.field_name,p.created_at,p.evidence_id",(cid,))
 c['events']=db.rows("SELECT * FROM wechat_agent_business.financing_events WHERE company_id=%s AND verification_status='SOURCE_REPORTED' ORDER BY announcement_date DESC NULLS LAST",(cid,))
 for event in c['events']:
  event['source_disclosures']=db.rows('SELECT d.*,a.title,a.url,a.publisher,a.published_at FROM wechat_agent_business.financing_disclosures d JOIN articles a ON a.id=d.article_id WHERE d.event_id=%s ORDER BY a.published_at',(event['event_id'],))
 c['review_pending_events']=db.rows("SELECT * FROM wechat_agent_business.financing_events WHERE company_id=%s AND verification_status!='SOURCE_REPORTED'",(cid,))
 c['evidence']=db.rows("SELECT f.*,a.title,a.url FROM wechat_agent_business.financing_evidence f JOIN wechat_agent_business.financing_events e USING(event_id) JOIN articles a ON a.id=f.article_id WHERE e.company_id=%s AND e.verification_status='SOURCE_REPORTED'",(cid,))
 return c
@router.get('/evidence/{aid}')
def evidence(aid:str):
 a=article(aid)
 if AGENT=='investment':return db.rows('SELECT * FROM wechat_agent_business.financing_evidence WHERE article_id=%s',(aid,))
 r=db.one('SELECT * FROM wechat_agent_business.research_extractions WHERE article_id=%s',(aid,))
 result=r or {'article_id':aid,'status':'NOT_EXTRACTED'}
 result['historical_evidence_url']='/api/split/articles/'+aid+'/research-history'
 return result

@router.get('/articles/{aid}/research-history')
def research_history(aid:str,limit:int=20,offset:int=0):
 if AGENT!='research':raise HTTPException(404,'仅行业研究Agent提供')
 if not 1<=limit<=100 or offset<0:raise HTTPException(422,'Invalid evidence pagination')
 a=article(aid)
 from wechat_research_history import history
 return history(a,limit,offset)

