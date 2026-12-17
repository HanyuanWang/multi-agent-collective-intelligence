"""Local read-only research service API and independent UI."""
import os
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import store
from .worker import Worker

worker = Worker()
from .weekly.weekly_runtime import create_runtime
weekly_worker, weekly_router = create_runtime(store)


@asynccontextmanager
async def lifespan(app):
    store.migrate()
    store.import_sources()
    if os.getenv('RT_WORKER', '1') == '1':
        worker.start()
    from . import summary_snapshot
    summary_snapshot.start()
    from . import author_product
    author_product.start()
    weekly_worker.start()
    from .agent_ai_extract import AI_ROUTER
    if AI_ROUTER is not None and AI_ROUTER.auto_runner.auto["enabled"]:
        AI_ROUTER.auto_runner.start_auto()
    try:
        yield
    finally:
        if AI_ROUTER is not None:
            AI_ROUTER.auto_runner.stop_auto()
        weekly_worker.close()
        author_product.close()
        summary_snapshot.close()
        worker.close()


app = FastAPI(title='科研技术 Agent', version='0.1.0', lifespan=lifespan)
from .monitor_api import router as monitor_router
app.include_router(monitor_router)
from .historical_api import router as historical_router
app.include_router(historical_router)
from .preanalysis_api import router as preanalysis_router
app.include_router(preanalysis_router)
from .topic_search_api import router as topic_search_router
app.include_router(topic_search_router)
from .topic_discovery_api import router as topic_discovery_router
app.include_router(topic_discovery_router)
from .author_api import router as author_router
app.include_router(author_router)
from .startup_api import router as startup_router
app.include_router(startup_router)
app.include_router(weekly_router)
# Operator-supplied API key drives article-level AI extraction with embedded rules.
from .agent_ai_extract import install as install_agent_ai
ai_router = install_agent_ai(app)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', 'testserver'])


@app.middleware('http')
async def protect_mutation(request: Request, call_next):
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
        origin = request.headers.get('origin')
        if origin and origin not in (f'http://127.0.0.1:{os.getenv("RT_PORT", "18790")}', f'http://localhost:{os.getenv("RT_PORT", "18790")}'):
            return JSONResponse({'detail': '仅接受本机工作台操作'}, status_code=403)
    response = await call_next(request)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


class Budget(BaseModel):
    max_items: int = Field(default=5, ge=1, le=100)
    max_seconds: int = Field(default=180, ge=30, le=3600)


class JobRequest(BaseModel):
    mode: str = 'on_demand'
    scope: dict
    budget: Budget = Field(default_factory=Budget)
    interval_seconds: int | None = Field(default=None, ge=3600, le=2592000)


def validated_job(body):
    if body.mode not in ('on_demand', 'backfill', 'continuous'):
        raise HTTPException(422, '未知任务模式')
    scope = dict(body.scope)
    if scope.get('provider') not in ('arxiv', 'github', 'official'):
        raise HTTPException(422, 'provider 必须为 arxiv、github 或 official')
    for key in ('query', 'url', 'start_date', 'end_date', 'source_id'):
        if key in scope and (not isinstance(scope[key], str) or len(scope[key]) > 2000):
            raise HTTPException(422, '检索参数不合法')
    if not scope.get('query') and not scope.get('url'):
        raise HTTPException(422, '请输入公开技术问题或链接')
    if scope.get('source_id'):
        source = store.one('SELECT config FROM source_registry WHERE id=%s', (scope['source_id'],))
        if not source or source['config']['owner_agent'] != 'research-technology':
            raise HTTPException(422, '该来源未归属科研 Agent')
        if scope.get('provider') != 'official' or scope.get('url') != source['config']['original_url']:
            raise HTTPException(422, '白名单巡检必须使用原登记入口')
    # Keep arbitrary additional input out of remote requests. No company identity inference.
    scope = {k: v for k, v in scope.items() if k in ('provider', 'query', 'url', 'start_date', 'end_date', 'source_id', 'include_robotics', 'follow_code', 'entry_only')}
    if not isinstance(scope.get('include_robotics', False), bool):
        raise HTTPException(422, '机器人范围开关须为布尔值')
    if any(not isinstance(scope.get(k, True), bool) for k in ('follow_code', 'entry_only')):
        raise HTTPException(422, '范围开关须为布尔值')
    return scope


@app.get('/api/access')
def access_mode():
    return {'mode': 'local', 'read_only': False, 'service': 'research-technology'}


@app.get('/api/health')
def health():
    return {'service': 'research-technology', 'database': bool(store.one('SELECT 1 AS connected')), 'data_as_of': store.timestamp()}


@app.get('/api/overview')
def overview():
    counts = store.one('''SELECT
        (SELECT count(*) FROM source_registry) AS sources,
        (SELECT count(*) FROM source_registry WHERE config->>'owner_agent'='research-technology') AS owned_sources,
        (SELECT count(*) FROM research_artifacts) AS artifacts,
        (SELECT count(*) FROM evidence) AS evidence,
        (SELECT count(*) FROM research_jobs WHERE status IN ('queued','retry_wait','scheduled')) AS queued,
        (SELECT count(*) FROM research_jobs WHERE status='running') AS running''')
    return {'counts': counts, 'worker': store.one("SELECT * FROM worker_health WHERE id='main'") or {},
            'recent_jobs': store.rows('SELECT * FROM research_jobs ORDER BY updated_at DESC LIMIT 12'),
            'gaps': ['当前使用规则摘录原文；未接通深度模型分析或逐表人工核验',
                     '白名单已登记不代表已经巡检；实验指标缺条件时不排序',
                     '企业归属和官方代码身份仅保存线索，不按同名自动确认'],
            'data_as_of': store.timestamp()}


@app.get('/api/sources')
def sources():
    return {'items': store.sources(), 'data_as_of': store.timestamp(),
            'suggested_extensions': ['OpenReview', 'ACL Anthology', 'PMLR', 'OpenAlex', 'Crossref'],
            'extensions_connected': False}


@app.get('/api/jobs')
def jobs():
    return {'items': store.rows('SELECT * FROM research_jobs ORDER BY created_at DESC LIMIT 200'), 'data_as_of': store.timestamp()}


@app.post('/api/jobs', status_code=201)
def submit(body: JobRequest):
    return store.create_job(body.mode, validated_job(body), body.budget.model_dump(), body.interval_seconds)


@app.get('/api/jobs/{job_id}')
def job(job_id: str):
    result = store.job(job_id)
    if not result:
        raise HTTPException(404, '任务不存在')
    return result


@app.post('/api/jobs/{job_id}/{action}')
def control(job_id: str, action: str):
    if action not in ('pause', 'resume', 'cancel'):
        raise HTTPException(404, '未知操作')
    try:
        result = store.control(job_id, action)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if not result:
        raise HTTPException(404, '任务不存在')
    return result


@app.get('/api/artifacts')
def artifacts(q: str = ''):
    return {'items': store.artifacts(q[:500]), 'data_as_of': store.timestamp()}


@app.get('/api/artifacts/{artifact_id}')
def artifact(artifact_id: str):
    result = store.artifact(artifact_id)
    if not result:
        raise HTTPException(404, '研究档案不存在')
    return result


@app.get('/api/evidence/{evidence_id}')
def evidence(evidence_id: str):
    result = store.one('SELECT * FROM evidence WHERE id=%s', (evidence_id,))
    if not result:
        raise HTTPException(404, '证据不存在')
    return result


@app.get('/api/artifacts/{artifact_id}/versions/{version_id}')
def version(artifact_id: str, version_id: str):
    result = store.one('SELECT * FROM artifact_versions WHERE artifact_id=%s AND id=%s', (artifact_id, version_id))
    if not result:
        raise HTTPException(404, '版本不存在')
    return result


@app.get('/api/changes')
def changes():
    return {'items': store.rows('SELECT * FROM change_events ORDER BY created_at DESC LIMIT 200'), 'data_as_of': store.timestamp()}


@app.get('/api/coverage')
def coverage():
    from .coverage import snapshot
    return snapshot()


class Lead(BaseModel):
    arxiv_id: str | None = Field(default=None, max_length=100)
    doi: str | None = Field(default=None, max_length=200)
    url: str | None = Field(default=None, max_length=2000)
    external_entity_id: str | None = Field(default=None, max_length=200)


@app.post('/api/integrations/leads', status_code=201)
def lead(body: Lead):
    import re
    if body.arxiv_id:
        if not re.fullmatch(r'(?:\d{4}\.\d{4,5}|[a-z-]+/\d{7})(?:v\d+)?', body.arxiv_id):
            raise HTTPException(422, 'arXiv ID 无效')
        scope = {'provider': 'arxiv', 'url': 'https://arxiv.org/abs/' + body.arxiv_id}
    elif body.url:
        host = urlsplit(body.url).hostname
        scope = {'provider': 'arxiv' if host == 'arxiv.org' else 'github' if host == 'github.com' else 'official', 'url': body.url}
    elif body.doi:
        raise HTTPException(422, 'DOI 已识别，但 DOI 元数据连接器尚未接通；请同时提交官方论文 URL')
    else:
        raise HTTPException(422, '需要 arXiv ID 或公开原始研究 URL')
    # An external entity ID is a hint, never an identity match or IP attribution.
    scope['integration_hint'] = {'external_entity_id': body.external_entity_id, 'relation_status': 'pending_review'}
    return store.create_job('on_demand', scope, {'max_items': 5, 'max_seconds': 180})


app.mount('/static', StaticFiles(directory=store.ROOT / 'web'), name='static')


@app.get('/')
def index():
    return FileResponse(store.ROOT / 'web/index.html')
