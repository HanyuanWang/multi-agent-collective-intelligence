"""Routes attached to the existing app with its mutation-origin middleware.

Worker and connection factory are injected so no second scheduler is created.
The 20-person endpoint stays gated until the real five-person acceptance passes.
"""
from datetime import datetime
from zoneinfo import ZoneInfo
from uuid import UUID
from typing import Literal
from fastapi import APIRouter,HTTPException
from pydantic import BaseModel,Field
from .weekly_jobs import create_job,control
from .weekly_status import status

class StartRequest(BaseModel):
    target_count:int=Field(default=20,ge=1,le=20)

def build_router(connection,worker,acceptance_ready,token_budget=40000,provider_name=lambda:'codex_chatgpt',allow_gap_run=lambda:False,job_defaults=lambda:{}):
    router=APIRouter(prefix='/api/weekly-scholars',tags=['weekly-scholars'])

    @router.get('/current')
    def current():
        with connection() as c:
            c.execute("SET LOCAL statement_timeout='5s'")
            row=c.execute('SELECT job_id FROM weekly_scholar_jobs ORDER BY created_at DESC LIMIT 1').fetchone()
            ready=worker.readiness()
            accepted=bool(acceptance_ready());gap_run=bool(allow_gap_run())
            return {'default_target':20,'enabled':(accepted or gap_run) and ready['ready'],
              'acceptance_ready':accepted,'pilot_gap_run_enabled':gap_run and not accepted,
              'execution_ready':ready['ready'],'readiness_reason':ready.get('reason'),'batch':status(c,row['job_id']) if row else None}

    @router.post('/jobs')
    def start(body:StartRequest):
        accepted=bool(acceptance_ready());gap_run=body.target_count!=5 and bool(allow_gap_run()) and not accepted
        if body.target_count!=5 and not accepted and not gap_run:
            raise HTTPException(409,'5位真实学者的端到端验收尚未通过，正式采集暂未启用')
        readiness=worker.readiness()
        if not readiness['ready']:raise HTTPException(503,readiness['reason'])
        year,week,_=datetime.now(ZoneInfo('Asia/Shanghai')).isocalendar()
        suffix=('acceptance' if body.target_count==5 and not accepted else
                ('weekly-gap' if body.target_count==20 else f'weekly-gap-{body.target_count}') if gap_run else
                f'weekly-{body.target_count}')
        key=f'{year}-W{week:02d}-'+suffix
        with connection() as c:
            c.execute("SET LOCAL statement_timeout='5s'")
            job,created=create_job(c,key,body.target_count,token_budget,
              {'model_provider':provider_name(),'manual_trigger':True,'pilot_gap_override':gap_run,**job_defaults()})
            jid=job['job_id']
        # Durable row commits before wake-up. Existing worker recovers committed jobs.
        worker.wake()
        return {'job_id':jid,'created':created}

    @router.get('/authors/{author_id}/latest')
    def latest_author_review(author_id:UUID):
        with connection() as c:
            c.execute("SET LOCAL statement_timeout='3s'")
            row=c.execute("""SELECT i.job_id,i.author_id,i.status,i.completed_at,i.startup_status,
              i.checkpoint->'startup' startup,i.checkpoint->'company_saved' company,
              j.status batch_status FROM weekly_scholar_items i JOIN weekly_scholar_jobs j USING(job_id)
              WHERE i.author_id=%s AND i.startup_search_completed_at IS NOT NULL
              ORDER BY i.completed_at DESC NULLS LAST,j.created_at DESC LIMIT 1""",(author_id,)).fetchone()
        return {'found':bool(row),'review':row}

    @router.get('/jobs/{job_id}')
    def detail(job_id:UUID,after_event_id:int=0):
        with connection() as c:
            c.execute("SET LOCAL statement_timeout='5s'")
            result=status(c,job_id,after_event_id)
        if result is None:raise HTTPException(404,'任务不存在')
        return result

    @router.post('/jobs/{job_id}/{action}')
    def change(job_id:UUID,action:Literal['pause','resume']):
        if action=='resume':
            readiness=worker.readiness()
            if not readiness['ready']:raise HTTPException(503,readiness['reason'])
        with connection() as c:
            c.execute("SET LOCAL statement_timeout='5s'")
            try:row=control(c,job_id,action)
            except ValueError as exc:raise HTTPException(404,str(exc)) from exc
        if action=='resume':worker.wake()
        return row

    return router
