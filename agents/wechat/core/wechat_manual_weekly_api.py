from datetime import date,datetime
from fastapi import APIRouter,HTTPException
from pydantic import BaseModel
class DateSelection(BaseModel):
 start_date: date | None = None
 end_date: date | None = None
 yuanbao_only: bool = False
import wi_db as db
from wechat_manual_weekly_jobs import create,view,resume,BJ
from wechat_investment_api import YuanbaoImport
router=APIRouter(prefix='/api/investment/manual-weekly')

@router.get('/worker/status')
def worker_status():
 from wechat_manual_weekly_worker import runtime
 return runtime()

@router.post('')
def start(request:DateSelection=DateSelection()):
 try:
  with db.connection() as c:return create(c,datetime.now(BJ),request.start_date,request.end_date,request.yuanbao_only)
 except ValueError as e:raise HTTPException(422,str(e))

@router.get('')
def jobs():
 return {'jobs':db.rows('SELECT job_id,start_date,end_date,status,created_at FROM wechat_agent_business.manual_weekly_jobs ORDER BY created_at DESC LIMIT 30')}

@router.get('/{job_id}')
def progress(job_id:str):
 try:
  with db.connection() as c:return view(c,job_id)
 except ValueError as e:raise HTTPException(404,str(e))

@router.post('/{job_id}/resume')
def retry(job_id:str):
 try:
  with db.connection() as c:return resume(c,job_id,datetime.now(BJ))
 except ValueError as e:raise HTTPException(422,str(e))

@router.post('/{job_id}/yuanbao-import')
def import_yuanbao(job_id:str,request:YuanbaoImport):
 from wechat_manual_yuanbao import import_results
 try:
  with db.connection() as c:return import_results(c,job_id,request.whitelist_id,[i.model_dump() for i in request.items])
 except ValueError as e:raise HTTPException(422,str(e))

@router.get('/{job_id}/articles')
def weekly_articles(job_id:str,channel:str='alpha',offset:int=0):
 if channel not in ('alpha','yuanbao'):raise HTTPException(422,'Invalid channel')
 job=db.one('SELECT plan_ids FROM wechat_agent_business.manual_weekly_jobs WHERE job_id=%s',(job_id,))
 if not job:raise HTTPException(404,'任务不存在')
 if channel=='alpha':
  rows=db.rows("""SELECT DISTINCT a.id,a.title,a.publisher,a.published_at,a.url,a.integrity_status
   FROM articles a JOIN wechat_agent_business.batch_items b ON b.article_id=a.id
   WHERE b.plan_id=ANY(%s) ORDER BY a.published_at DESC,a.id LIMIT 21 OFFSET %s""",(job['plan_ids'],max(0,offset)))
 else:
  rows=db.rows("""SELECT DISTINCT a.id,a.title,a.publisher,a.published_at,a.url,a.integrity_status
   FROM articles a JOIN wechat_agent_business.yuanbao_search_evidence y ON y.article_id=a.id
   WHERE y.manual_job_id=%s ORDER BY a.published_at DESC,a.id LIMIT 21 OFFSET %s""",(job_id,max(0,offset)))
 return {'articles':rows[:20],'has_more':len(rows)>20}

@router.post('/{job_id}/yuanbao-start')
def start_yuanbao(job_id:str):
 from wechat_yuanbao_browser import start
 try:
  with db.connection() as c:return start(c,job_id)
 except ValueError as e:raise HTTPException(422,str(e))

class YuanbaoCollect(BaseModel):
 whitelist_id: str
 headful: bool = False

@router.post('/{job_id}/yuanbao-collect')
def collect_yuanbao(job_id:str,request:YuanbaoCollect):
 """页面内采集单条来源：同步执行，结果直接回给页面。"""
 from wechat_yuanbao_browser import collect_one
 try:return collect_one(job_id,request.whitelist_id,request.headful)
 except ValueError as e:raise HTTPException(422,str(e))

@router.get('/{job_id}/search-results')
def yuanbao_results(job_id:str,offset:int=0):
 rows=db.rows("""SELECT evidence_id,title,source_account,published_at,displayed_date,original_url,match_status,fetch_state,content_status,reason,article_id
 FROM wechat_agent_business.yuanbao_search_evidence WHERE manual_job_id=%s ORDER BY imported_at,evidence_id LIMIT 21 OFFSET %s""",(job_id,max(0,offset)))
 return {'items':rows[:20],'has_more':len(rows)>20}
