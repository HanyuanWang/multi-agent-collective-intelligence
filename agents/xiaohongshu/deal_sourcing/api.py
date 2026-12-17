from uuid import UUID
from typing import Literal
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from . import service

router=APIRouter(prefix='/api/investment/xhs',tags=['venture-projects'])
class Discover(BaseModel):
 investment_theme:str=Field(min_length=1,max_length=200)
 technology_subtopics:list[str]=Field(default_factory=list,max_length=20)
 geography:str|None=None
 project_stage:str|None=None
 min_evidence_level:Literal['A','B','C']='C'
 max_results:int=Field(default=15,ge=1,le=50)
 search_mode:Literal['local','local_then_verify']='local'

def call(fn,*args,**kwargs):
 try:return fn(*args,**kwargs)
 except KeyError:raise HTTPException(404,'Project not found')
 except ValueError as exc:raise HTTPException(422,str(exc))

@router.post('/discover')
def discover(p:Discover):return call(service.discover,**p.model_dump())
@router.get('/projects/{project_id}')
def profile(project_id:UUID):return call(service.profile,project_id)
@router.get('/projects/{project_id}/evidence')
def evidence(project_id:UUID):return call(service.get_evidence,project_id)
@router.post('/projects/{project_id}/verify')
def verify(project_id:UUID):return call(service.request_verify,project_id)
@router.get('/watchlist')
def watchlist(investment_theme:str,max_results:int=20):return call(service.watchlist,investment_theme,max_results)
@router.get('/metrics')
def metrics():return service.metrics()
@router.get('/jobs/{job_id}')
def job(job_id:UUID):
 with service.s.db() as c:
  row=c.execute('select * from venture_project_jobs where job_id=%s',(job_id,)).fetchone()
  if not row:raise HTTPException(404,'Job not found')
  return row
