"""WeChat Investment Intelligence: local API, independent UI and durable worker."""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import asyncio
import hashlib
import os
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
from fastapi import FastAPI, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import JSONResponse, FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ConfigDict
import wi_db as db
import wi_worker as worker
import wi_registry as registry
import wi_providers as providers

PORT=int(os.getenv('WI_PORT','18780'))


@asynccontextmanager
async def lifespan(app):
    from wi_service_guard import service_instance
    with service_instance(ROOT/'server.py', PORT):
        if os.getenv('WI_READ_ONLY')=='1':
            db.one('SELECT 1 AS ok')
        else:
            db.migrate()
            report=registry.import_original()
            db.log('独立公众号 Agent 已启动',details=report)
        if os.getenv('WI_DISABLE_WORKER')!='1' and os.getenv('WI_READ_ONLY')!='1':
            from wi_recovery import initialize_channels
            channel_report=initialize_channels()
            db.log('独立通道与检查点恢复机制已加载',details=channel_report)
            from wi_runtime import initialize_scope
            initialize_scope()
            worker.start()
        import wi_collection_ui
        wi_collection_ui.start()
        try:
            yield
        finally:
            worker.STOP.set()
            wi_collection_ui.STOP.set()


app=FastAPI(title='微信公众号投研情报 Agent',version='1.0.0',lifespan=lifespan)


async def _local_reference_lookup(request:Request):
    # Explicit local research reads may append access logs and evidence anchors;
    # they never start acquisition or refresh jobs while browsing is paused.
    if request.method!='POST' or request.url.path!='/api/research/wechat/search':
        return False
    try:
        if int(request.headers.get('content-length','0'))>64_000:return False
        body=await request.body()
        if len(body)>64_000:return False
        import json
        payload=json.loads(body)
        return isinstance(payload,dict) and payload.get('search_mode')=='local'
    except (ValueError,TypeError,UnicodeDecodeError):
        return False


@app.middleware('http')
async def local_only(request:Request,call_next):
    host=request.headers.get('host','').split(':')[0]
    peer=request.client.host if request.client else ''
    if host not in ('127.0.0.1','localhost','testserver') or peer not in ('127.0.0.1','::1','testclient',''):
        return JSONResponse({'detail':'仅允许本机访问'},403)
    origin=request.headers.get('origin')
    if origin:
        try:
            parsed=urlsplit(origin)
            if parsed.hostname not in ('127.0.0.1','localhost') or parsed.port!=PORT or parsed.scheme!='http':
                return JSONResponse({'detail':'禁止外站调用本机接口'},403)
        except ValueError: return JSONResponse({'detail':'无效来源'},403)
    if request.method in ('POST','PATCH','PUT','DELETE') and not origin and request.headers.get('x-local-request')!='1':
        return JSONResponse({'detail':'需要本机请求标识'},403)
    local_lookup=await _local_reference_lookup(request) if os.getenv('WI_READ_ONLY')=='1' else False
    if os.getenv('WI_READ_ONLY')=='1' and request.method not in ('GET','HEAD','OPTIONS') and not local_lookup and not request.url.path.startswith(('/api/collection-ui/','/api/split/','/api/investment/')):
        return JSONResponse({'detail':'当前处于浏览模式，后台采集已暂停。',
                             'code':'PAUSED_BY_USER','read_only':True},423)
    budget_token=db.HTTP_READ_BUDGET.set(request.method in ('GET','HEAD') or local_lookup)
    try:
        size=int(request.headers.get('content-length','0'))
        if size>22_000_000: return JSONResponse({'detail':'请求文件超过 20MB 限制'},413)
        response=await call_next(request)
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['Content-Security-Policy']="default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'"
        response.headers['Cache-Control']='no-store'
        return response
    except HTTPException: raise
    except (db.psycopg.errors.QueryCanceled,db.psycopg.errors.LockNotAvailable,db.psycopg.OperationalError) as exc:
        return JSONResponse({'detail':'数据库暂时繁忙，读取已限时结束；已有资料仍保留，请稍后刷新。','error_type':type(exc).__name__},503,headers={'Retry-After':'15'})
    except Exception as exc:
        return JSONResponse({'detail':'本地服务操作失败，请查看运行日志','error_type':type(exc).__name__},500)
    finally:
        db.HTTP_READ_BUDGET.reset(budget_token)


class Input(BaseModel):
    model_config=ConfigDict(extra='forbid')


class Submit(Input):
    urls:list[str]=Field(min_length=1,max_length=500)
    source_kind:str='wechat'
    store_content:bool=True
    refresh:bool=False
    allow_model:bool=False


class Search(Input):
    query:str=Field(min_length=1,max_length=300)
    account:str=Field(default='',max_length=150)
    store_content:bool=True


class Source(Input):
    name:str=Field(min_length=1,max_length=200)
    kind:str
    url:str=Field(default='',max_length=8192)
    account_name:str=Field(default='',max_length=200)
    interval_minutes:int=Field(default=360,ge=5,le=100800)
    enabled:bool=True
    store_content:bool=True


class SourcePatch(Input):
    enabled:bool


class Extraction(Input):
    allow_model:bool=False


class WeReadCollect(Input):
    account:str=Field(min_length=1,max_length=200)
    latest:bool=True
    manual_probe:bool=True
    monitor:bool=False


class Pause(Input):
    paused:bool


class Verification(Input):
    user_completed_verification:bool=False


class ReviewSample(Input):
    size:int=Field(default=200,ge=1,le=2000)


class HumanReview(Input):
    batch_id:str
    directory_id:str
    reviewer:str=Field(min_length=1,max_length=150)
    independent:bool
    checked_facts:int=Field(ge=0)
    supported_correct:int=Field(ge=0)
    annotated_target_facts:int=Field(ge=0)
    correctly_extracted:int=Field(ge=0)
    gold_relevance:str
    severe_errors:list[str]=[]
    notes:str=Field(default='',max_length=10000)


def article_view(row):
    return {**row['document'],**{k:v for k,v in row.items() if k!='document'}}


def fact_rows(track='',q='',category='',article_id=None,*,entity_names=None,limit=3000,with_attribution=True,offset=0):
    if entity_names is not None and not entity_names:
        return []
    sql='''SELECT f.*,a.title AS article_title,a.url AS source_url,a.publisher,a.published_at,
        a.source_kind FROM cq_active_facts f JOIN articles a ON a.id=f.article_id AND a.version=f.article_version
        WHERE f.active AND a.duplicate_of IS NULL AND (%s='' OR f.track=%s) AND (%s='' OR f.entity_name ILIKE %s OR f.quote ILIKE %s OR f.value::text ILIKE %s)
        AND (%s='' OR f.category=%s) AND (%s::text IS NULL OR f.article_id=%s)'''
    args=[track,track,q,'%'+q+'%','%'+q+'%','%'+q+'%',category,category,article_id,article_id]
    if entity_names is not None:
        sql+=' AND f.entity_name=ANY(%s)'
        args.append(entity_names)
    sql+=' ORDER BY f.extracted_at DESC,f.id'
    if limit is not None:
        sql+=' LIMIT %s'
        args.append(limit)
    if offset:
        sql+=' OFFSET %s';args.append(max(0,offset))
    with db.connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        conn.execute("SET LOCAL lock_timeout='3s'")
        conn.execute("SET LOCAL statement_timeout='15s'")
        conn.execute("SET LOCAL transaction_timeout='25s'")
        rows=conn.execute(sql,args).fetchall()
        if with_attribution:
            from wi_source_attribution import attach_attributions
            return attach_attributions(rows,conn=conn)
        return rows


@app.get('/api/health')
def health():
    db.one('SELECT 1 AS ok')
    return {'ok':True,'database':'PostgreSQL','schema':db.SCHEMA,
            'worker_alive':bool(worker.THREAD and worker.THREAD.is_alive()),'port':PORT,
            'read_only':os.getenv('WI_READ_ONLY')=='1'}


@app.get('/api/overview')
def overview(include_acquisition:bool=True):
    from wi_article_quality import overview as acquisition_overview
    stats=db.one('''SELECT (SELECT count(*) FROM articles WHERE duplicate_of IS NULL) AS articles,
        (SELECT count(*) FROM articles WHERE analysis_allowed AND duplicate_of IS NULL) AS full_articles,
        (SELECT count(*) FROM cq_active_companies c WHERE EXISTS (SELECT 1 FROM cq_active_facts f JOIN articles a ON a.id=f.article_id AND a.version=f.article_version WHERE f.active AND a.duplicate_of IS NULL AND f.track='startup' AND f.entity_name=c.name)) AS companies,
        (SELECT count(*) FROM cq_active_facts f JOIN articles a ON a.id=f.article_id AND a.version=f.article_version WHERE a.duplicate_of IS NULL AND f.active) AS facts,
        (SELECT count(*) FROM jobs WHERE status IN ('queued','running','retry_wait','paused_budget','quota_exhausted','rate_limited')) AS pending,
        (SELECT count(*) FROM jobs WHERE status IN ('restricted','failed','blocked','needs_login','auth_required','rate_limited')) AS restricted''')
    # Read the displayed latest facts directly; unrelated rows need no source attribution.
    funding=fact_rows(category='funding',limit=12)
    industry=fact_rows(track='industry',limit=12)
    return {'stats':stats,'acquisition':acquisition_overview() if include_acquisition else None,'funding':funding,
            'industry':industry,
            'alerts':db.rows("SELECT id,error,status,blocked_state,blocked_condition,resume_after,updated_at FROM jobs WHERE status IN ('failed','restricted','blocked','needs_login','auth_required','quota_exhausted','rate_limited') ORDER BY updated_at DESC LIMIT 8")}


@app.get('/api/articles')
def articles(q:str='',limit:int=200,offset:int=0):
    return db.rows('''SELECT id,title,url,publisher,published_at,collected_at,source_kind,integrity_status,
        analysis_allowed,version FROM articles WHERE duplicate_of IS NULL AND (title ILIKE %s OR document->>'markdown' ILIKE %s)
        ORDER BY collected_at DESC LIMIT %s OFFSET %s''',('%'+q+'%','%'+q+'%',min(max(limit,1),1000),max(offset,0)))


@app.get('/api/article-growth')
def article_growth(summary:bool=False):
    from wi_article_quality import overview as growth
    data=growth()
    if summary:
        # The dashboard consumes aggregates; detailed evidence remains in the full API/export.
        keys=('ready','metrics','levels','months','window_start','window_end','observed_at','snapshot_cache')
        return {key:data[key] for key in keys if key in data}
    return data


class ArticleSearchRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    subject:str=Field(min_length=1,max_length=120)
    window_start:str='2025-01-01T00:00:00+08:00'
    window_end:str|None=None
    path:str='C'
    provider:str='bing_public_rss'
    campaign_id:str|None=None


@app.post('/api/article-search')
def article_search(data:ArticleSearchRequest):
    from wi_article_search import create_campaign,ensure_shard
    from wi_scope import parse_timestamp
    from datetime import datetime,timezone
    if data.provider not in ('bing_public_rss','web_tool_bridge'):raise HTTPException(422,'未配置的搜索提供方')
    if data.path not in ('A','B','C'):raise HTTPException(422,'搜索路径必须是A/B/C')
    start=parse_timestamp(data.window_start);end=parse_timestamp(data.window_end) if data.window_end else datetime.now(timezone.utc)
    if not start or not end or start>=end:raise HTTPException(422,'检索时间窗口无效')
    campaign=db.one('SELECT * FROM article_search_campaigns WHERE id=%s',(data.campaign_id,)) if data.campaign_id else create_campaign(start,end)
    if not campaign:raise HTTPException(404,'搜索批次不存在')
    shard=ensure_shard(campaign['id'],data.subject,start,end,path=data.path,provider=data.provider)
    job=(db.enqueue('article_search',{'shard_id':shard['id'],'channel_id':'article_search'},'article-search:'+shard['id'])
        if data.provider!='web_tool_bridge' else None)
    return {'campaign_id':campaign['id'],'shard':shard,'job':job,'actual_search_executed':False,
            'note':'任务已保存；只有真实搜索执行后才有文章发现结果'}


@app.get('/api/article-search/{campaign_id}')
def article_search_status(campaign_id:str):
    campaign=db.one('SELECT * FROM article_search_campaigns WHERE id=%s',(campaign_id,))
    if not campaign:raise HTTPException(404,'搜索批次不存在')
    states=db.rows('SELECT status,count(*) n,sum(actual_search_count) actual_searches FROM article_search_shards WHERE campaign_id=%s GROUP BY status',(campaign_id,))
    return {'campaign':campaign,'states':states,'full_history_coverage_verified':False}


@app.get('/api/articles/{aid}')
def article(aid:str):
    row=db.one('SELECT * FROM articles WHERE id=%s',(aid,))
    if not row: raise HTTPException(404,'文章不存在')
    return {**article_view(row),'facts':fact_rows(article_id=aid)}


@app.get('/api/articles/{aid}/versions')
def versions(aid:str):
    return db.rows('SELECT version,content_hash,created_at,document FROM article_versions WHERE article_id=%s ORDER BY version DESC',(aid,))


@app.get('/api/articles/{aid}/export')
def export_article(aid:str):
    row=article(aid)
    return Response(row.get('markdown',''),media_type='text/markdown; charset=utf-8',headers={'Content-Disposition':f'attachment; filename="article-{aid}.md"'})


@app.post('/api/articles/{aid}/extract')
def extract_again(aid:str,data:Extraction=Extraction()):
    row=article(aid)
    if not row['analysis_allowed']: raise HTTPException(409,'文章完整性尚未满足分析要求')
    if data.allow_model and row['source_kind']=='manual': raise HTTPException(409,'本地导入文件仅限本地规则分析')
    return db.enqueue('extract',{'article_id':aid,'allow_model':data.allow_model},'extract:'+aid+':'+db.uid())


@app.get('/api/facts')
def facts(track:str='',q:str='',category:str='',limit:int=3000,offset:int=0):
    return fact_rows(track,q,category,limit=max(1,min(limit,3000)),offset=max(0,offset))


@app.get('/api/companies')
def companies(q:str='',limit:int=100,offset:int=0):
    limit=max(1,min(limit,1000)); offset=max(0,offset)
    with db.connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        conn.execute("SET LOCAL lock_timeout='3s'")
        conn.execute("SET LOCAL statement_timeout='15s'")
        rows=conn.execute('''SELECT c.* FROM cq_active_companies c WHERE (name ILIKE %s OR data::text ILIKE %s) AND EXISTS
            (SELECT 1 FROM cq_active_facts f JOIN articles a ON a.id=f.article_id AND a.version=f.article_version
            WHERE f.entity_name=c.name AND f.track='startup' AND f.active AND a.duplicate_of IS NULL)
            ORDER BY created_at DESC,id LIMIT %s OFFSET %s''',('%'+q+'%','%'+q+'%',limit,offset)).fetchall()
    # List previews need field values, not full article versions or publisher attribution.
    facts=fact_rows(track='startup',entity_names=[r['name'] for r in rows],limit=None,with_attribution=False)
    from collections import defaultdict
    by_name=defaultdict(list)
    for fact in facts: by_name[fact['entity_name']].append(fact)
    for row in rows: row['facts']=by_name[row['name']]
    return rows


@app.get('/api/companies/{cid}')
def company(cid:str):
    row=db.one('SELECT * FROM cq_active_companies WHERE id=%s',(cid,))
    if not row: raise HTTPException(404,'企业不存在')
    # Filter before reading evidence: old facts must not disappear behind a global LIMIT.
    row['facts']=fact_rows(track='startup',entity_names=[row['name']],limit=None)
    return row


@app.get('/api/sources')
def sources(): return db.rows('SELECT * FROM sources ORDER BY enabled DESC,name')


@app.post('/api/sources')
def source_create(data:Source):
    try: return registry.register(data.model_dump())
    except ValueError as exc: raise HTTPException(422,str(exc))


@app.patch('/api/sources/{sid}')
def source_toggle(sid:str,data:SourcePatch):
    row=db.one('UPDATE sources SET enabled=%s,next_run_at=now() WHERE id=%s RETURNING *',(data.enabled,sid))
    if not row: raise HTTPException(404,'来源不存在')
    return row


@app.post('/api/sources/{sid}/check')
def source_check(sid:str):
    source=db.one('SELECT * FROM sources WHERE id=%s',(sid,))
    if not source: raise HTTPException(404,'来源不存在')
    return db.enqueue('discover',{'query':source['name']},'check:'+sid+':'+db.uid(),sid)


@app.post('/api/submit')
def submit(data:Submit):
    if data.source_kind not in ('wechat','official'): raise HTTPException(422,'无效来源类型')
    results=[]
    for url in data.urls:
        try: results.append(worker.submit(url,data.source_kind,data.store_content,refresh=data.refresh,allow_model=data.allow_model))
        except ValueError as exc: results.append({'url':url,'error':str(exc)})
    return {'jobs':results,'queued':sum(bool(r.get('id')) for r in results)}


@app.post('/api/search')
def search(data:Search):
    return db.enqueue('discover',{'query':data.query,'account':data.account,'store_content':data.store_content},'search:'+db.uid())


@app.post('/api/import')
async def import_document(file:UploadFile=File(...),url:str=Form(''),store_content:bool=Form(True)):
    filename=Path(file.filename or 'document').name
    if Path(filename).suffix.lower() not in ('.html','.htm','.md','.markdown','.pdf'):
        raise HTTPException(422,'支持 HTML、Markdown 和 PDF')
    raw=await file.read(20_000_001)
    if len(raw)>20_000_000: raise HTTPException(413,'文件超过 20MB')
    if not raw: raise HTTPException(422,'文件为空')
    if not store_content:
        from wi_acquisition import import_file
        doc=import_file(filename,raw,url,False)
        return db.enqueue('document',{'document':doc},'metadata-file:'+hashlib.sha256(raw).hexdigest()+':'+url)
    folder=ROOT/'uploads';folder.mkdir(exist_ok=True)
    key=hashlib.sha256(raw).hexdigest(); path=folder/(db.uid()+Path(filename).suffix.lower())
    path.write_bytes(raw)
    return db.enqueue('import',{'file':path.name,'filename':filename,'url':url,'store_content':store_content},
                      'file:'+key+':'+url+':'+str(store_content))


@app.get('/api/jobs')
def jobs(limit:int=1000,summary:bool=False,offset:int=0):
    size=max(1,min(limit,1000))
    fields="""id,kind,status,attempts,max_attempts,paused,updated_at,created_at,available_at,error,
        source_id,business_state,blocked_state,channel_id,payload->>'article_id' AS article_id,
        left(COALESCE(NULLIF(payload->>'subject',''),NULLIF(payload->>'query',''),NULLIF(payload->>'url',''),
             NULLIF(payload->>'account_name',''),NULLIF(payload->>'title',''),kind),500) AS display_title,
        jsonb_strip_nulls(jsonb_build_object('collection_status',result->'collection_status',
            'phase',result->'phase','message',result->'message','reason',result->'reason')) AS result""" if summary else '*'
    sql='SELECT '+fields+' FROM jobs ORDER BY created_at DESC,id LIMIT %s'
    args=[size]
    if offset:sql+=' OFFSET %s';args.append(max(0,offset))
    return db.rows(sql,tuple(args))


@app.post('/api/jobs/{jid}/retry')
def retry(jid:str):
    row=db.one('''UPDATE jobs SET status='queued',attempts=0,available_at=now(),error='',worker_token=NULL,
        lease_until=NULL,business_state='RUNNING',updated_at=now() WHERE id=%s AND status IN ('failed','restricted','completed','blocked','partial','paused_budget') RETURNING *''',(jid,))
    if not row: raise HTTPException(409,'任务正在执行或等待重试，不能重复运行')
    db.log('用户请求重试',job_id=jid)
    return row


@app.patch('/api/jobs/{jid}/pause')
def job_pause(jid:str,data:Pause):
    row=db.one('UPDATE jobs SET paused=%s,updated_at=now() WHERE id=%s RETURNING *',(data.paused,jid))
    if not row:raise HTTPException(404,'任务不存在')
    return row


@app.get('/api/delivery/overview')
def delivery_overview():
    import wi_delivery
    return wi_delivery.overview()


@app.get('/api/quality')
def quality():
    import wi_quality
    return wi_quality.metrics()


@app.post('/api/quality/sample')
def quality_sample(data:ReviewSample):
    import wi_quality
    try:return wi_quality.freeze_sample(data.size)
    except ValueError as exc:raise HTTPException(409,str(exc))


@app.post('/api/quality/review')
def quality_review(data:HumanReview):
    import wi_quality
    try:return wi_quality.record_review(data.model_dump())
    except ValueError as exc:raise HTTPException(422,str(exc))


@app.get('/api/scope')
def delivery_scope():
    import wi_delivery
    return wi_delivery.scope_manifest()


@app.get('/api/history-coverage')
def delivery_coverage():
    import wi_delivery
    return wi_delivery.history_coverage()


@app.get('/api/directory')
def delivery_directory():
    import wi_delivery
    return wi_delivery.article_manifest()


@app.get('/api/exceptions')
def delivery_exceptions():
    import wi_delivery
    return wi_delivery.exceptions()


@app.get('/api/identity-observations')
def identity_observations():
    return db.rows('''SELECT o.*,m.subject,m.account_name FROM source_identity_observations o
        JOIN scope_members m ON m.id=o.member_id ORDER BY o.observed_at DESC LIMIT 2000''')


@app.post('/api/delivery/export')
def delivery_export():
    import wi_delivery
    return wi_delivery.create_package()


@app.get('/api/delivery/package/{package_id}')
def delivery_package(package_id:str):
    import wi_delivery
    try:path=wi_delivery.package_path(package_id)
    except (ValueError,FileNotFoundError):raise HTTPException(404,'交付包不存在')
    return FileResponse(path,media_type='application/zip',filename=path.name)


@app.post('/api/delivery/resume')
def delivery_resume(data:Verification):
    if not data.user_completed_verification:raise HTTPException(409,'请先在官方网页完成本人验证；不能把准备验证当作已完成')
    from wi_weread import revalidate_after_user_verification
    import wi_scope
    member=next((m for m in wi_scope.scope_rows() if m['stable_id']),None)
    if not member:raise HTTPException(409,'没有可确认的公众号标识')
    try:result=revalidate_after_user_verification(member['stable_id'],user_attested=True)
    except Exception as exc:raise HTTPException(409,str(exc))
    if isinstance(result.get('articles'),list) or result.get('verified') or result.get('ok') or result.get('status')=='ok':
        from wi_channels import sync_status,resume_eligible_jobs
        sync_status()
        result['checkpoint_resume']=resume_eligible_jobs(1000)
    return result


@app.get('/api/companies/{cid}/collection')
def company_library_collection(cid:str):
    from wi_processing import company_collection
    row=company(cid)
    return company_collection(row['name'])


@app.get('/api/providers')
def provider_status(): return providers.capabilities()


@app.get('/api/body-batches/status')
def body_batch_status():
    from wi_body_batch_status import status
    return status()


@app.get('/api/channels')
def channel_status():
    from wi_channels import status_rows
    return status_rows()


@app.get('/api/channels/{channel_id}/events')
def channel_events(channel_id:str,limit:int=100):
    return db.rows('SELECT * FROM channel_events WHERE channel_id=%s ORDER BY created_at DESC LIMIT %s',
                   (channel_id,min(500,max(1,limit))))


@app.get('/api/checkpoints')
def checkpoints(limit:int=200,offset:int=0):
    return db.rows('''SELECT j.id,j.kind,j.status,j.business_state,j.channel_id,j.channel_scope,
        j.blocked_state,j.blocked_condition,j.resume_after,j.attempts,j.network_attempts,
        j.payload->>'account_id' AS account_id,j.payload->>'month' AS month,
        j.payload->'offset' AS page_offset,j.payload->'cursor' AS cursor,j.result->'checkpoint' AS checkpoint,
        j.payload->>'scope_version' AS scope_version,j.updated_at
        FROM jobs j WHERE j.status NOT IN ('completed') ORDER BY j.created_at
        LIMIT %s OFFSET %s''',(min(1000,max(1,limit)),max(0,offset)))


@app.post('/api/archives/directory')
async def directory_archive(file:UploadFile=File(...),account_id:str=Form(...),
        storage_authorized:bool=Form(False),permission_reason:str=Form('')):
    from wi_fallback import import_directory_archive
    raw=await file.read(20_000_001)
    if len(raw)>20_000_000:raise HTTPException(413,'请按批次导入合法归档，每批20MB；不限制整个任务总量')
    try:return import_directory_archive(account_id,Path(file.filename or 'archive.json').name,raw,
                                        storage_authorized,permission_reason)
    except ValueError as exc:raise HTTPException(422,str(exc))


@app.get('/api/coverage')
def coverage():
    return {'scope':'observed_requests_only_not_all_history',
        'registered_accounts':db.one("SELECT count(*) AS n FROM sources WHERE kind='wechat'")['n'],
        'tested_accounts':db.one("SELECT count(DISTINCT source_id) AS n FROM jobs WHERE kind='weread_list' AND status='completed'")['n'],
        'body_jobs':db.rows("SELECT status,count(*) AS n FROM jobs WHERE kind='weread_read' GROUP BY status"),
        'history_verified':False,'notes':'最新文章采集与全历史覆盖分别统计；正文完整不代表图片或事实已独立核验'}


@app.get('/api/weread/status')
def weread_status():
    from wi_weread import status
    s=status()
    return s


@app.post('/api/weread/collect')
def weread_collect(data:WeReadCollect):
    source=db.one("SELECT * FROM sources WHERE kind='wechat' AND account_name=%s ORDER BY created_at LIMIT 1",(data.account,))
    if not source: raise HTTPException(422,'账号尚未登记，请先在公众号账号库添加并核实账号标识')
    book_id=source['identity_evidence'].get('book_id')
    if not book_id: raise HTTPException(422,'此账号缺少已核对的微信读书公众号标识，不能按名称猜测绑定')
    if data.monitor:
        db.one("UPDATE sources SET enabled=true,capabilities=capabilities || %s,next_run_at=now()+interval '6 hours' WHERE id=%s RETURNING id",
               (db.Jsonb({'preferred_provider':'weread'}),source['id']))
    run_id=db.uid()
    return db.enqueue('weread_list',{'book_id':book_id,'latest':data.latest,'manual_probe':data.manual_probe,'run_id':run_id},'weread-list:'+run_id,source['id'])


@app.get('/api/logs')
def logs(limit:int=500,summary:bool=False):
    fields='id,created_at,level,message,job_id' if summary else '*'
    return db.rows('SELECT '+fields+' FROM logs ORDER BY created_at DESC LIMIT %s',(max(1,min(limit,500)),))


def quality_call(name,**kwargs):
    import wi_dq_reports as reports
    try:return getattr(reports,name)(**kwargs)
    except reports.QualityNotReady as exc:raise HTTPException(503,str(exc))
    except LookupError as exc:raise HTTPException(404,str(exc))
    except ValueError as exc:raise HTTPException(422,str(exc))


@app.get('/api/quality/overview')
def quality_overview():return quality_call('overview')


@app.get('/api/quality/entities')
def quality_entities(status:str='',q:str='',limit:int=100,offset:int=0,company_ids:str=''):
    ids=list(dict.fromkeys(company_ids.split(','))) if company_ids else None
    if ids and len(ids)>1000: raise HTTPException(422,'单次最多读取1000个企业核验记录')
    return quality_call('entities',status=status,q=q,limit=limit,offset=offset,company_ids=ids)


@app.get('/api/quality/entities/{company_id}')
def quality_entity(company_id:str):return quality_call('entity_detail',company_id=company_id)


@app.get('/api/quality/funding')
def quality_funding(status:str='VERIFIED',q:str='',limit:int=100,offset:int=0):
    return quality_call('funding',status=status,q=q,limit=limit,offset=offset)


@app.get('/api/quality/funding/{event_id}')
def quality_funding_detail(event_id:str):
    return quality_call('funding_detail',event_id=event_id)


@app.get('/api/quality/accounts')
def quality_accounts(q:str='',limit:int=100,offset:int=0):
    return quality_call('accounts',q=q,limit=limit,offset=offset)


@app.get('/api/quality/months')
def quality_months(q:str='',limit:int=100,offset:int=0):
    return quality_call('months',q=q,limit=limit,offset=offset)


@app.get('/api/quality/reviews')
def quality_reviews(status:str='',limit:int=100,offset:int=0):
    return quality_call('reviews',status=status,limit=limit,offset=offset)


@app.get('/api/quality/corrections')
def quality_corrections(limit:int=100,offset:int=0):
    return quality_call('corrections',limit=limit,offset=offset)


@app.get('/api/quality/runs')
def quality_runs(limit:int=100,offset:int=0):
    return quality_call('runs',limit=limit,offset=offset)


@app.get('/api/quality/export/{kind}.json')
def quality_export(kind:str):return quality_call('export_report',kind=kind)


class QualityRunRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    window_start:str='2025-01-01T00:00:00+08:00'
    window_end:str|None=None


@app.post('/api/quality/runs')
def quality_run_start(data:QualityRunRequest=QualityRunRequest()):
    from wi_verification import start_quality_run
    return start_quality_run(window_start=data.window_start,window_end=data.window_end)


app.mount('/static',StaticFiles(directory=ROOT/'web'),name='static')


@app.get('/')
def index(): return FileResponse(ROOT/'web/index.html')





# Independent research endpoints extend the existing application and local-only middleware.
class ResearchReclassify(Input):
    batch_size:int=Field(default=50,ge=1,le=100)

class ResearchVerify(Input):
    url:str=Field(min_length=8,max_length=8192)

class ResearchEvidence(Input):
    source_id:str
    paragraph_id:str
    quote:str=Field(min_length=1,max_length=12000)
    relation:str
    reason:str=Field(min_length=5,max_length=4000)

def research_call(method,*args,**kwargs):
    import wi_industry_store as research
    try:return getattr(research,method)(*args,**kwargs)
    except LookupError as exc:raise HTTPException(404,str(exc))
    except ValueError as exc:raise HTTPException(400,str(exc))

@app.get('/api/research/corpus-quality')
def research_corpus_quality(limit:int=50,offset:int=0,quality_status:str='',record_type:str=''):
    import wi_corpus_quality as corpus
    try:return corpus.overview(limit=limit,offset=offset,quality_status=quality_status,record_type=record_type)
    except ValueError as exc:raise HTTPException(400,str(exc))


@app.get('/api/research/overview')
def research_overview():return research_call('overview')

@app.get('/api/research/documents')
def research_documents(q:str='',track:str='',sector:str='',category:str='',technology_route:str='',topic:str='',institution:str='',author:str='',published_after:str='',published_before:str='',data_year:int|None=None,company:str='',paper:str='',source:str='',verification_status:str='',limit:int=50,offset:int=0):
    return research_call('documents',q=q,track=track,sector=sector,category=category,technology_route=technology_route,topic=topic,institution=institution,author=author,published_after=published_after,published_before=published_before,data_year=data_year,company=company,paper=paper,source=source,verification_status=verification_status,limit=limit,offset=offset)

@app.get('/api/research/documents/{document_id}')
def research_detail(document_id:str):return research_call('detail',document_id)

@app.get('/api/research/topics')
def research_topics():return research_call('topics')

@app.get('/api/research/runs')
def research_runs():return {'items':db.rows('SELECT * FROM research_runs ORDER BY created_at DESC LIMIT 100')}

@app.get('/api/research/export')
def research_export():
    import wi_industry_store as research
    rows=db.rows(research.CURRENT+'SELECT * FROM current ORDER BY identity_key')
    return {'overview':research.overview(),'documents':rows,'claims_are_not_all_verified':True}

@app.post('/api/research/reclassify')
def research_reclassify(data:ResearchReclassify=ResearchReclassify()):return research_call('create_reclassification',data.batch_size)

@app.post('/api/research/observations/{observation_id}/verify')
def research_verify(observation_id:str,data:ResearchVerify):return research_call('queue_verification',observation_id,data.url)

@app.post('/api/research/observations/{observation_id}/evidence')
def research_evidence(observation_id:str,data:ResearchEvidence):return research_call('record_evidence',observation_id,**data.model_dump())



# Field-level research evidence quality, additive to the original research library.
def research_quality_call(method,*args,**kwargs):
    import wi_research_quality as quality
    try:return getattr(quality,method)(*args,**kwargs)
    except LookupError as exc:
        if method=='overview_snapshot':raise HTTPException(503,str(exc),headers={'Retry-After':'30'})
        raise HTTPException(404,str(exc))
    except ValueError as exc:raise HTTPException(400,str(exc))

@app.get('/api/research/quality/overview')
def research_quality_overview():return research_quality_call('overview_snapshot')

@app.get('/api/research/quality/claims')
def research_quality_claims(document_id:str='',topic:str='',cohort:str='',status:str='',verification_status:str='',research_type:str='',body_complete:bool|None=None,limit:int=50,offset:int=0):
    return research_quality_call('claims',document_id=document_id,topic=topic,cohort=cohort,status=status,verification_status=verification_status,research_type=research_type,body_complete=body_complete,limit=limit,offset=offset)

@app.get('/api/research/quality/claims/{research_id}')
def research_quality_claim(research_id:str):return research_quality_call('claim_detail',research_id)

@app.get('/api/research/quality/cases')
@app.get('/api/research/quality/pilot')
def research_quality_cases(cohort:str='',outcome:str='',limit:int=80,offset:int=0):
    return research_quality_call('cases',cohort=cohort,outcome=outcome,limit=limit,offset=offset)

from wi_reference_api import router as reference_router
app.include_router(reference_router)

from wi_collection_ui import router as collection_ui_router
# Shared business collection router is registered by run.py

if __name__=='__main__':
    import uvicorn
    uvicorn.run(app,host='127.0.0.1',port=PORT,log_level='info')
