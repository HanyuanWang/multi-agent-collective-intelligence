import pg_store as store
from fastapi import FastAPI,HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from psycopg import sql
app=FastAPI(title='Xiaohongshu Venture Intelligence',version='0.2')
TABLES=['source_accounts','search_keywords','collection_jobs','raw_notes','companies','company_aliases','investment_events','technology_events','evidence_records','verification_tasks','job_logs','job_attempts','field_verifications','verification_sources','entity_validation','query_result_fingerprints','adapter_status']
@app.get('/api/data/{table}')
def data(table:str,q:str='',limit:int=100):
 if table not in TABLES:raise HTTPException(404)
 limit=max(1,min(limit,500))
 with store.db() as c:
  return c.execute(sql.SQL('SELECT * FROM {} WHERE to_jsonb({})::text ILIKE %s LIMIT %s').format(sql.Identifier(table),sql.Identifier(table)),('%'+q+'%',limit)).fetchall()
@app.get('/api/coverage')
def coverage():
 with store.db() as c:
  counts={t:c.execute(sql.SQL('SELECT count(*) AS n FROM {}').format(sql.Identifier(t))).fetchone()['n'] for t in TABLES}
  jobs=c.execute('SELECT kind,status,coverage_status,count(*) AS n FROM collection_jobs GROUP BY 1,2,3').fetchall()
 return {'counts':counts,'jobs':jobs,'historical_total':None,'coverage':'unknown','scope_start':'2025-01-01T00:00:00+08:00','real_data_acceptance':'not_passed'}
class Job(BaseModel):kind:str;target:str
@app.post('/api/jobs')
def create_job(j:Job):
 try:return {'id':store.enqueue(j.kind,j.target)}
 except ValueError as e:raise HTTPException(400,str(e))
@app.post('/api/jobs/{job_id}/{action}')
def control(job_id:str,action:str):
 if action not in ['pause','resume']:raise HTTPException(400)
 with store.db() as c:
  r=c.execute("UPDATE collection_jobs SET status=%s WHERE id=%s::uuid AND status<>'running' RETURNING id",('paused' if action=='pause' else 'queued',job_id)).fetchone()
 if not r:raise HTTPException(409,'Unknown or running task')
 return r
@app.get('/',response_class=HTMLResponse)
def home():return (store.ROOT/'pg-index.html').read_text(encoding='utf-8')
from identity import verify_identity,reconcile_event
class IdentityReview(BaseModel):
 kind:str
 value:str
 evidence_id:str
@app.post('/api/companies/{company_id}/identity')
def identity_review(company_id:str,p:IdentityReview):
 try:
  with store.db() as c:return {'canonical_company_id':verify_identity(c,company_id,p.kind,p.value,p.evidence_id)}
 except ValueError as e:raise HTTPException(400,str(e))
class EventReview(BaseModel):
 round_name:str
 event_date:str
 amount_text:str
 currency:str
 investors:list[str]
 evidence_id:str
@app.post('/api/events/{event_id}/reconcile')
def event_review(event_id:str,p:EventReview):
 try:
  with store.db() as c:return {'canonical_event_id':reconcile_event(c,event_id,**p.model_dump())}
 except ValueError as e:raise HTTPException(400,str(e))


@app.get('/api/workspace')
def workspace():
 with store.db() as c:
  notes=c.execute("""SELECT n.note_id,n.original_url,n.published_at,n.body,n.body_status,n.media_status,n.collected_at,n.payload->>'title' AS title,n.payload->>'author_nickname' AS author,n.payload->>'date_display' AS date_display,n.payload->>'discovery_keyword' AS keyword,a.category,a.value_score,a.review_reason,a.model_status,coalesce(sc.status,'date_unknown') AS scope_status,
 coalesce((SELECT status='admitted' FROM note_admission na WHERE na.note_id=n.note_id),false) AND coalesce(sc.status,'date_unknown')<>'outside_scope' AS high_value,(SELECT status FROM note_admission na WHERE na.note_id=n.note_id) AS lead_status
 FROM raw_notes n LEFT JOIN note_analysis a USING(note_id) LEFT JOIN note_scope sc USING(note_id) ORDER BY (length(coalesce(n.body,''))>0) DESC,n.collected_at DESC LIMIT 500""").fetchall()
  companies=c.execute("SELECT * FROM companies WHERE merged_into IS NULL AND status NOT IN ('extraction_rejected','non_company','identity_review_required') ORDER BY name").fetchall()
  events=c.execute("SELECT i.*,co.name AS company,e.note_id,e.quote,e.locator FROM investment_events i LEFT JOIN companies co ON co.id=i.company_id JOIN evidence_records e ON e.id=i.evidence_id WHERE i.announcement_status NOT LIKE 'duplicate_of:%' AND i.verification_status IN ('verified','disclosure_verified') ORDER BY i.event_date DESC NULLS LAST").fetchall()
  publications=c.execute("SELECT l.note_id,l.subject,l.verification,v.url AS source_url FROM strict_lead_candidates l JOIN verification_sources v ON v.id=l.verified_source_id WHERE l.status='admitted'").fetchall()
  evidence=c.execute('SELECT * FROM evidence_records ORDER BY note_id,locator').fetchall()
  jobs=c.execute('SELECT * FROM collection_jobs ORDER BY created_at DESC LIMIT 100').fetchall()
  logs=c.execute('SELECT * FROM job_logs ORDER BY at DESC LIMIT 30').fetchall()
  schedules=c.execute('SELECT count(*) AS total,min(next_run) AS next_run FROM daily_schedules WHERE enabled').fetchone()
  sources=c.execute("SELECT * FROM source_accounts ORDER BY CASE research_status WHEN 'priority_candidate' THEN 0 WHEN 'promising_candidate' THEN 1 ELSE 2 END,research_score DESC NULLS LAST,nickname").fetchall()
 return {'notes':notes,'publications':publications,'companies':companies,'events':events,'evidence':evidence,'jobs':jobs,'logs':logs,'sources':sources,'schedules':schedules,'policy':{'mode':'text_only','qovia':'disabled','browser':'dedicated_browser_background','historical_coverage':'unknown'}}


@app.get('/coverage',response_class=HTMLResponse)
def coverage_page():return (store.ROOT/'coverage.html').read_text(encoding='utf-8')

@app.get('/api/quality')
def data_quality():
 from quality import quality
 return quality()
@app.get('/api/browser')
def get_browser():
 with store.db() as c:return {'browser':c.execute('SELECT * FROM browser_state WHERE id=1').fetchone(),'alerts':c.execute('SELECT * FROM agent_alerts WHERE resolved_at IS NULL ORDER BY created_at DESC').fetchall()}
@app.post('/api/browser/resume')
def resume_browser():
 from browser_cdp import probe_manual_resume
 from browser_executor import browser_status
 with store.db() as c:previous=c.execute('SELECT status FROM browser_state WHERE id=1').fetchone()
 st=probe_manual_resume();browser_status(st['status'],st.get('reason'))
 if st['status']=='ready':
  with store.db() as c:
   if previous and previous['status'] in ['blocked','login_required']:
    c.execute("UPDATE browser_state SET next_allowed_at=now()+interval '3 minutes',recovery_remaining=5 WHERE id=1")
    c.execute("INSERT INTO job_logs(status,detail) VALUES('manual_verification_resumed','Official verification checked; 3 minute cooldown, then at most one task start per minute for first five tasks')")
   c.execute("UPDATE agent_alerts SET resolved_at=now() WHERE resolved_at IS NULL")
   c.execute("UPDATE collection_jobs SET status='queued',blocked_reason=NULL WHERE status='blocked' AND (blocked_reason LIKE 'LOGIN_%' OR blocked_reason LIKE 'CAPTCHA_%' OR blocked_reason LIKE 'ACCESS_RESTRICTED%' OR blocked_reason LIKE 'BROWSER_DISCONNECTED%')")
 if st['status']=='ready':
  with store.db() as c:st['recovery']=c.execute('SELECT next_allowed_at,recovery_remaining FROM browser_state WHERE id=1').fetchone()
 return st


@app.get('/api/verification/fields')
def verification_fields():
 with store.db() as c:return c.execute("SELECT v.*,s.url,s.source_type,s.title FROM field_verifications v LEFT JOIN verification_sources s ON s.id=v.source_id ORDER BY v.created_at DESC LIMIT 500").fetchall()
@app.get('/api/scale/latest')
def scale_latest():
 with store.db() as c:
  b=c.execute('SELECT * FROM batch_runs ORDER BY started_at DESC LIMIT 1').fetchone()
  if not b:return {'status':'no_batch'}
  stats=c.execute("SELECT count(DISTINCT target) FILTER(WHERE kind='keyword') AS distinct_searches,count(DISTINCT target) FILTER(WHERE kind IN ('account','profile_review')) AS checked_accounts FROM collection_jobs WHERE started_at>=%s",(b['started_at'],)).fetchone()
  profiles=c.execute("SELECT count(*) AS n FROM source_accounts WHERE profile_url IS NOT NULL AND research_status IN ('topic_screened_candidate','promising_candidate','priority_candidate')").fetchone()['n']
  return {'batch':b,'execution':stats,'initial_screened_profile_candidates':profiles,'adapters':c.execute('SELECT * FROM adapter_status').fetchall(),'field_verification':c.execute('SELECT field,status,count(*) AS n FROM field_verifications GROUP BY 1,2').fetchall()}



@app.get('/api/leads')
def strict_leads(status:str='pending_verification'):
 if status not in ['pending_verification','admitted']:raise HTTPException(400)
 with store.db() as c:return c.execute('SELECT l.*,n.original_url,n.published_at,s.url AS verification_url FROM strict_lead_candidates l JOIN raw_notes n USING(note_id) LEFT JOIN verification_sources s ON s.id=l.verified_source_id WHERE l.status=%s ORDER BY l.created_at DESC LIMIT 500',(status,)).fetchall()

@app.get('/api/verification/candidates')
def candidate_reviews(subject:str=''):
 with store.db() as c:
  return c.execute("SELECT r.*,l.subject,l.note_id,n.original_url,v.url AS verification_url,v.source_type FROM candidate_field_reviews r JOIN strict_lead_candidates l ON l.id=r.candidate_id JOIN raw_notes n ON n.note_id=l.note_id JOIN verification_sources v ON v.id=r.source_id WHERE l.subject ILIKE %s ORDER BY r.checked_at DESC LIMIT 500",('%'+subject+'%',)).fetchall()

@app.get('/api/pipeline')
def pipeline_metrics():
 import importlib,durable_pipeline
 return importlib.reload(durable_pipeline).metrics()

@app.get('/api/pipeline/candidates')
def pipeline_candidates(limit:int=100):
 with store.db() as c:return c.execute("SELECT ce.*,n.original_url,n.payload->>'title' title,e.quote FROM candidate_events ce JOIN raw_notes n USING(note_id) JOIN evidence_records e ON e.id=ce.evidence_id ORDER BY ce.created_at DESC LIMIT %s",(max(1,min(limit,500)),)).fetchall()

@app.get('/api/pipeline/fields')
def pipeline_fields(note_id:str):
 with store.db() as c:return c.execute("SELECT f.*,e.quote,n.original_url FROM candidate_field_evidence f JOIN evidence_records e ON e.id=f.evidence_id JOIN raw_notes n ON n.note_id=f.note_id WHERE f.note_id=%s ORDER BY f.claim_id,f.field",(note_id,)).fetchall()

@app.get('/api/pipeline/notes')
def pipeline_notes(q:str='',status:str='',limit:int=100):
 with store.db() as c:return c.execute("SELECT note_id,original_url,published_at,fetch_status,fetch_error,body,payload->>'title' title FROM raw_notes WHERE (payload->>'title' ILIKE %s OR note_id=%s) AND (%s='' OR fetch_status=%s) ORDER BY (length(coalesce(body,''))>0) DESC,collected_at DESC LIMIT %s",('%'+q+'%',q,status,status,max(1,min(limit,500)))).fetchall()

from model_auth_routes import install_model_auth
install_model_auth(app,store)

from research_api import install as install_research
install_research(app)
@app.get('/research-ui.js')
def research_script():
 from fastapi.responses import Response
 return Response((store.ROOT/'research-ui.js').read_text(encoding='utf-8'),media_type='application/javascript')

from internal_api import install as install_internal
install_internal(app)

from research_evidence.ui_routes import router as image_evidence_router
app.include_router(image_evidence_router)

from deal_sourcing.api import router as venture_router
app.include_router(venture_router)

from daily_leads import install as install_daily_leads
install_daily_leads(app)
@app.get('/daily-leads-ui.js')
def daily_leads_script():
 from fastapi.responses import Response
 return Response((store.ROOT/'daily-leads-ui.js').read_text(encoding='utf-8'),media_type='application/javascript')

from ama_campaign import install as install_ama
install_ama(app)
@app.get('/ama-ui.js')
def ama_script():
 from fastapi.responses import Response
 return Response((store.ROOT/'ama-ui.js').read_text(encoding='utf-8'),media_type='application/javascript')

from ama_profiles import install as install_ama_profiles
install_ama_profiles(app)
from ama_material_batches import install as install_ama_materials
install_ama_materials(app)



from ama_daily import router as ama_daily_router
app.include_router(ama_daily_router)

from workbench_catalog import router as workbench_router
app.include_router(workbench_router)
@app.get('/focused-workbench.js')
def focused_workbench_script():
 from fastapi.responses import Response
 return Response((store.ROOT/'focused-workbench.js').read_text(encoding='utf-8'),media_type='application/javascript')

@app.get('/accounts')
def account_whitelist_page():
 from fastapi.responses import HTMLResponse
 return HTMLResponse((store.ROOT/'accounts.html').read_text(encoding='utf-8'))

from company_profile_api import router as company_profile_router
app.include_router(company_profile_router)

from entity_directory_api import router as entity_router
app.include_router(entity_router)
@app.get('/entities')
def entity_page():
 from fastapi.responses import HTMLResponse
 return HTMLResponse((store.ROOT/'entities.html').read_text(encoding='utf-8'))
@app.get('/entity-directory.js')
def entity_script():
 from fastapi.responses import Response
 return Response((store.ROOT/'entity-directory.js').read_text(encoding='utf-8'),media_type='application/javascript')

from entity_incremental import install as entity_incremental_install
entity_incremental_install(app)

from company_profile_incremental import install as company_profile_incremental_install
company_profile_incremental_install(app)

# Operator-supplied API key drives article-level AI extraction with embedded rules.
from agent_ai_extract import install as install_agent_ai
ai_router = install_agent_ai(app)

from fastapi.responses import HTMLResponse
from pathlib import Path as _Path
@app.get('/model-settings',response_class=HTMLResponse)
def model_settings_page():
 return (_Path(__file__).resolve().parent/'model-settings.html').read_text(encoding='utf-8')


# 项目触达中心：独立扩展模块，只新增路由与 outreach_* 表，不改动采集核心逻辑。
from outreach_api import install as install_outreach
install_outreach(app)

if __name__=='__main__':
 import os,uvicorn
 # 端口可用 XHS_PORT 覆盖；默认 18777 与既有工作台链接保持一致。
 uvicorn.run(app,host=os.getenv('XHS_BIND_HOST','127.0.0.1'),port=int(os.getenv('XHS_PORT','18777')),access_log=False)

