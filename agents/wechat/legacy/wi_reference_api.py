"""Reference retrieval HTTP API; no report generation or model calls."""
from __future__ import annotations
import hashlib,json,time
from datetime import date,datetime,timezone
from typing import Literal
from fastapi import APIRouter,Request
from fastapi.responses import JSONResponse
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel,Field,ConfigDict,model_validator
import wi_reference_access as access

router=APIRouter(prefix='/api/research/wechat',tags=['Research references'])

class SearchRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    query:str=Field(min_length=1,max_length=1200)
    topics:list[str]=Field(default_factory=list,max_length=12)
    start_date:date|None=None
    end_date:date|None=None
    event_start_date:date|None=None
    event_end_date:date|None=None
    event_date_kind:Literal['announcement','event','funding_month','release','founding']|None=None
    limit:int=Field(default=20,ge=1,le=20)
    offset:int=Field(default=0,ge=0,le=200)
    source_tiers:list[str]=Field(default_factory=list,max_length=8)
    source_accounts:list[str]=Field(default_factory=list,max_length=20)
    article_types:list[str]=Field(default_factory=list,max_length=12)
    identity_verified_only:bool=False
    require_original:bool=False
    min_evidence_level:Literal['A','B','C','D']='D'
    search_mode:Literal['local','hybrid','refresh']='hybrid'
    response_mode:Literal['compact','evidence']='compact'
    output_mode:Literal['compact','evidence']|None=None
    sort_by:Literal['relevance','authority']='relevance'
    idempotency_key:str|None=Field(default=None,max_length=128)
    @model_validator(mode='after')
    def validate_dates(self):
        if not self.query.strip() or chr(0) in self.query:raise ValueError('Invalid research query')
        if self.start_date and self.end_date and self.start_date>self.end_date:
            raise ValueError('start_date must not be later than end_date')
        if self.event_start_date and self.event_end_date and self.event_start_date>self.event_end_date:
            raise ValueError('event_start_date must not be later than event_end_date')
        if self.output_mode:self.response_mode=self.output_mode
        for values in (self.topics,self.source_tiers,self.source_accounts,self.article_types):
            if any(not s.strip() or len(s)>160 for s in values):raise ValueError('Invalid filter value')
        return self

class RefreshRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    query:str=Field(min_length=1,max_length=500)
    topics:list[str]=Field(default_factory=list,max_length=12)
    start_date:date|None=None
    end_date:date|None=None
    limit:int=Field(default=20,ge=1,le=20)
    idempotency_key:str|None=Field(default=None,max_length=128)
    @model_validator(mode='after')
    def validate_dates(self):
        if not self.query.strip() or chr(0) in self.query:raise ValueError('Invalid research query')
        if any(not t.strip() or len(t)>160 or chr(0) in t for t in self.topics):raise ValueError('Invalid topic value')
        if self.start_date and self.end_date and self.start_date>self.end_date:
            raise ValueError('start_date must not be later than end_date')
        return self

def _invoke(request,scope,operation,params,fn,status=200):
    began=time.monotonic();rid=None;client=None
    try:
        client=access.authenticate(request.headers.get('authorization',''),scope)
        access.consume_budget(client,operation)
        rid=access.begin_request(client,operation,params)
        result=fn(client,rid)
        if not isinstance(result,dict):result={'data':result}
        result['request_id']=rid
        usage=result.setdefault('usage',{})
        usage.update(llm_calls=0,llm_tokens=0)
        access.finish_request(rid,result,status=status,elapsed_ms=(time.monotonic()-began)*1000,
                              cache_hit=bool(usage.get('cache_hit')),external_calls=int(usage.get('external_searches',0)))
        return JSONResponse(jsonable_encoder(result),status_code=status)
    except Exception as exc:
        if isinstance(exc,access.ReferenceError):error=exc
        elif isinstance(exc,PermissionError):error=access.ReferenceError('CONTENT_PERMISSION_REQUIRED',str(exc),403)
        elif isinstance(exc,LookupError):error=access.ReferenceError('NOT_FOUND_OR_UNAVAILABLE',str(exc),404)
        elif isinstance(exc,ValueError):error=access.ReferenceError('INVALID_REQUEST',str(exc),422)
        else:error=access.ReferenceError('REFERENCE_SERVICE_UNAVAILABLE','检索暂未完成；保留原数据，请稍后重试。',503,
                                         {'error_type':type(exc).__name__})
        body={'request_id':rid,'error':{'code':error.code,'message':str(error),**error.details},
              'coverage_notes':['本次失败不代表资料不存在或来源没有发布相关文章。']}
        try:
            if not rid:rid=access.begin_request(client,operation,{'query':params.get('query','')})
            body['request_id']=rid
            access.finish_request(rid,body,status=error.status,error_code=error.code,
                                  elapsed_ms=(time.monotonic()-began)*1000)
        except Exception:pass
        return JSONResponse(body,status_code=error.status,
            headers={'Retry-After':str(error.details['retry_after'])} if error.status==429 and error.details.get('retry_after') else {'WWW-Authenticate':'Bearer'} if error.status==401 else None)

def _search(client,rid,params):
    from wi_reference_retrieval import search_local,VERSION
    key=access.digest(json.dumps({'client':client['client_id'],'parameters':params,'retrieval_version':VERSION},sort_keys=True,ensure_ascii=False))
    mark=access.corpus_watermark()
    cached=access.read_cache(key,mark) if params['search_mode']!='refresh' else None
    result=cached or search_local(params)
    if not cached:access.write_cache(key,mark,result)
    # Cache contains local retrieval only: caller request IDs and jobs are rebuilt.
    result=json.loads(json.dumps(result,default=str,ensure_ascii=False))
    result.setdefault('coverage_notes',[])
    result.setdefault('usage',{}).update(cache_hit=cached is not None,llm_calls=0,llm_tokens=0,external_searches=0)
    result['data_retrieved_at']=result.get('retrieved_at')
    result['retrieved_at']=datetime.now(timezone.utc).isoformat()
    result['persisted_evidence_count']=access.persist_evidence(rid,result.get('results',[]))
    rows=result.get('results',[])
    supported=sum(bool(r.get('evidence_item_count',len(r.get('evidence_items') or []))) for r in rows)
    needs_external=len(rows)<min(params['limit'],5) or supported<min(params['limit'],3)
    result['freshness_jobs']=[]
    if params['search_mode']=='refresh' or (params['search_mode']=='hybrid' and needs_external):
        if 'refresh' not in client['scopes']:
            result['coverage_notes'].append('本地覆盖不足；此调用方没有外部补充检索权限，仍返回已有资料。')
        else:
            try:
                from wi_reference_refresh import create_refresh_job
                job=create_refresh_job(client,rid,{**params,'limit':min(params['limit'],20)})
                result['freshness_jobs'].append(job)
                result['coverage_notes'].append('外部补充通过持久任务执行；任务创建不等于已获取新文章，请查询任务状态。')
            except Exception as exc:
                from wi_channels import ChannelBlocked
                if isinstance(exc,(access.ReferenceError,ChannelBlocked)):
                    result['external_search_status']={'state':getattr(exc,'channel_state',getattr(exc,'code','BLOCKED')),
                        'reason':str(exc),'request_sent':False}
                    result['coverage_notes'].append('外部补充暂不可执行；本地资料与证据仍可用。')
                else:raise
    return result

@router.post('/search')
def search(request:Request,data:SearchRequest):
    params=data.model_dump(mode='json')
    return _invoke(request,'search','search',params,lambda c,r:_search(c,r,params))

@router.get('/topics')
def topics(request:Request):
    from wi_reference_topics import list_topics,VERSION
    return _invoke(request,'read','topics',{},lambda c,r:{'topics':list_topics(),'dictionary_version':VERSION})

@router.get('/articles/{article_id}')
def article(request:Request,article_id:str,mode:Literal['compact','evidence','full']='evidence'):
    def read(client,rid):
        from wi_reference_retrieval import get_article
        allowed=access.can_export_full(client,article_id) if mode=='full' else False
        if mode=='full' and not allowed:
            raise access.ReferenceError('FULLTEXT_PERMISSION_REQUIRED',
                '全文分发需要 full 权限和该文章有效许可；可用 evidence 模式读取有限引用与原始链接。',403)
        row=get_article(article_id,include_full=mode=='full',allow_full=allowed)
        access.persist_evidence(rid,[row])
        if mode=='compact':
            row['evidence_items']=[];row['key_findings']=[]
        return row
    return _invoke(request,'read','article',{'article_id':article_id,'mode':mode},read)

@router.get('/evidence/{evidence_id:path}')
def evidence(request:Request,evidence_id:str):
    from wi_reference_retrieval import get_evidence
    return _invoke(request,'read','evidence',{'evidence_id':evidence_id},lambda c,r:get_evidence(evidence_id))

@router.post('/refresh')
def refresh(request:Request,data:RefreshRequest):
    from wi_reference_refresh import create_refresh_job
    params=data.model_dump(mode='json')
    return _invoke(request,'refresh','refresh',params,lambda c,r:create_refresh_job(c,r,params),status=202)

@router.post('/feeds/{source_id}/sync')
def sync_feed(request:Request,source_id:str):
    from wi_reference_feed import enqueue_feed_sync
    return _invoke(request,'refresh','feed_sync',{'source_id':source_id},
                   lambda c,r:enqueue_feed_sync(c,r,source_id),status=202)

@router.get('/jobs/{job_id}')
def job(request:Request,job_id:str):
    from wi_reference_refresh import get_job
    return _invoke(request,'read','job',{'job_id':job_id},lambda c,r:get_job(c,job_id))

@router.get('/capabilities')
def capabilities(request:Request):
    def describe(client,rid):
        from wi_wechat_agent_kit import capabilities as kit_capabilities
        return {'service':'yanxu-wechat-reference-retrieval','search_modes':['local','hybrid','refresh'],
          'response_modes':['compact','evidence'],'article_modes':['compact','evidence','full'],
          'event_date_filters':['event_start_date','event_end_date','event_date_kind'],'event_date_basis':'CURRENT_CONFIRMED_FIELD_EVIDENCE_ONLY_NO_PUBLICATION_FALLBACK',
          'default_response_mode':'compact','default_limit':20,'max_limit':20,'fulltext_requires_article_grant':True,
          'publisher_identity_is_not_fact_verification':True,'upstream':kit_capabilities(),
          'scopes':client['scopes'],'external_discovery_is_best_effort':True}
    return _invoke(request,'read','capabilities',{},describe)


@router.get('/schema')
def response_schema(request:Request):
    from pathlib import Path
    return _invoke(request,'read','schema',{},lambda c,r:{'schema':json.loads((Path(__file__).parent/'reference-response.schema.json').read_text('utf-8'))})
