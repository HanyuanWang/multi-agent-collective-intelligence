"""Workbench router factory. Worker readiness is supplied by the verified adapter."""
from datetime import date
from typing import Literal
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from .read_model import company_timeline
from .event_run_details import run_details
from .event_discovery_read_model import latest_discovery
from .vc_weekly import latest_weekly
from .portfolio import portfolio
from . import collection

class RunInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    window_days: Literal[7,30,90] = 7
    max_age_years: int = Field(default=10,ge=0,le=100)
    early_rounds: list[str] = Field(default_factory=lambda:['种子轮','天使轮','Pre-A轮','A轮','A+轮'],max_length=30)
    max_calls: int = Field(default=50,ge=1,le=1000)

class CollectionInput(BaseModel):
    """采集窗口：优先用 start_date/end_date；未给时回落到 days（兼容旧调用）。"""
    model_config = ConfigDict(extra='forbid')
    days: Literal[7,30,90] | None = None
    start_date: date | None = None
    end_date: date | None = None
    trigger: Literal['manual','scheduled'] = 'manual'

def build_router(connection, readiness, enqueue):
    router=APIRouter(prefix='/api/venture')

    @router.get('/status')
    def status():
        """采集就绪状态：天眼查授权 + Node 运行时 + 表是否已建。

        前端不直接读这个接口（顶部徽标读 /collection/status），保留它是为了让人用 curl 一眼
        判断「采不了」到底卡在哪一步。
        """
        state=readiness()
        with connection() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            installed=conn.execute("SELECT to_regclass('venture_financing_events') AS relation").fetchone()['relation'] is not None
            return {**state,'ready':bool(state.get('ready') and installed),
                    'reason':state.get('reason','') if installed else '融资模块数据库迁移尚未应用'}

    @router.get('/vc-weekly')
    def vc_weekly(run_id:str|None=None):
        with connection() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            try:
                return latest_weekly(conn,run_id)
            except LookupError:
                raise HTTPException(404,'该轮采集结果不存在') from None

    @router.get('/agencies')
    def agencies():
        with connection() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            if conn.execute("SELECT to_regclass('venture_vc_agencies') AS relation").fetchone()['relation'] is None:
                raise HTTPException(503,'白名单机构库迁移尚未应用')
            rows=collection.agency_list(conn)
            latest=latest_weekly(conn)
            return {'total':len(rows),'groups':len({r['group'] for r in rows}),'agencies':rows,
                    'run':latest.get('run'),'coverage':latest.get('coverage',[]),
                    'limitations':latest.get('limitations',[])}

    @router.get('/collection/status')
    def collection_status():
        with connection() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            if conn.execute("SELECT to_regclass('venture_collection_jobs') AS relation").fetchone()['relation'] is None:
                return {'storage_ready':False,'tyc':collection.tyc_credential(),'ai':collection.ai_status(),
                        'node':{'available':bool(collection.node_binary())},'job':None,'agencies_total':0}
            return {'storage_ready':True,**collection.status(conn)}

    @router.get('/portfolio')
    def portfolio_view():
        """全库企业清单：不做轮次筛选，按最近一次融资日期倒序。"""
        with connection() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            return portfolio(conn)

    @router.post('/collection/run')
    def collection_run(body:CollectionInput|None=None):
        payload=body or CollectionInput()
        try:
            with connection() as conn:
                return collection.start(conn,days=payload.days,trigger=payload.trigger,
                                        start_day=payload.start_date,end_day=payload.end_date)
        except PermissionError:
            raise HTTPException(409,'天眼查授权不可用，请先在本机完成授权') from None
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from None
        except RuntimeError as exc:
            raise HTTPException(409,'采集组件不可用：'+str(exc)) from None

    @router.get('/collection/jobs/{job_id}')
    def collection_job(job_id:str):
        with connection() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            if conn.execute("SELECT to_regclass('venture_collection_jobs') AS relation").fetchone()['relation'] is None:
                raise HTTPException(503,'采集任务表尚未建立')
            job=collection.get_job(conn,job_id)
            if job is None:
                raise HTTPException(404,'任务不存在')
            return job

    @router.get('/companies/{company_id}/sector')
    def company_sector(company_id:str):
        """企业唯一主赛道及其判定依据（可回溯到命中的原文关键词）。"""
        with connection() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            row=conn.execute(
                '''SELECT c.name,c.primary_sector,c.sector_name,c.parent_sector,c.sector_status,
                          c.classification_basis,c.classification_version,c.classified_at,
                          c.ai_relevance_status,c.technology_tags,c.sector_evidence,
                          c.details->>'core_technology' AS business_description
                   FROM companies c WHERE c.id=%s''',(company_id,)).fetchone()
            if not row:
                raise HTTPException(404,'企业不存在')
            classified=None
            if conn.execute("SELECT to_regclass('sector_taxonomy_versions') AS relation").fetchone()['relation']:
                version=row['classification_version'] or 'YX-AI-1.0'
                tax=conn.execute('SELECT version,taxonomy FROM sector_taxonomy_versions WHERE version=%s',(version,)).fetchone()
                if tax:
                    entry=None
                    for item in (tax['taxonomy'] or {}).get('sectors',[]):
                        if item.get('code')==row['primary_sector']:
                            entry=item;break
                    classified={'version':tax['version'],'sector':entry}
            tags=row['technology_tags'] if isinstance(row['technology_tags'],list) else []
            return {
                'company_id':company_id,
                'name':row['name'],
                'primary_sector':row['primary_sector'],
                'sector_name':row['sector_name'],
                'parent_sector':row['parent_sector'],
                'sector_status':row['sector_status'] or 'PRIMARY_SECTOR_PENDING',
                'classification_basis':row['classification_basis'],
                'classification_version':row['classification_version'],
                'classified_at':row['classified_at'].isoformat() if row['classified_at'] else None,
                'ai_relevance_status':row['ai_relevance_status'],
                'technology_tags':tags,
                'sector_evidence':row['sector_evidence'],
                'business_description':row['business_description'],
                'taxonomy':classified,
            }

    @router.get('/companies/{company_id}/timeline')
    def timeline(company_id:str):
        with connection() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            if not conn.execute('SELECT id FROM companies WHERE id=%s',(company_id,)).fetchone():
                raise HTTPException(404,'企业不存在')
            if conn.execute("SELECT to_regclass('venture_financing_events') AS relation").fetchone()['relation'] is None:
                raise HTTPException(503,'融资模块数据库迁移尚未应用')
            return company_timeline(conn,company_id)

    @router.post('/event-discovery/runs')
    @router.post('/runs')
    def create_run(body:RunInput):
        state=readiness()
        if not state.get('ready'):
            raise HTTPException(409,state.get('reason') or '天眼查采集尚未就绪')
        return enqueue(body.model_dump())

    @router.get('/event-discovery/runs/{run_id}')
    @router.get('/runs/{run_id}')
    def get_run(run_id:str):
        with connection() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            if conn.execute("SELECT to_regclass('venture_event_discovery_runs') AS relation").fetchone()['relation'] is None:
                raise HTTPException(503,'融资模块数据库迁移尚未应用')
            result=run_details(conn,run_id)
            if result is None:
                raise HTTPException(404,'任务不存在')
            return result

    return router
