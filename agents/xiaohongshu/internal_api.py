"""Local service contract. Writes enqueue work, never claim collection/verification success."""
import ipaddress
from urllib.parse import urlsplit
from uuid import UUID
from typing import Literal
from fastapi import APIRouter,Depends,Request,HTTPException
from pydantic import BaseModel,ConfigDict,Field
import pg_store as s,durable_pipeline as p

def guard(request:Request):
 try:local=ipaddress.ip_address(request.client.host).is_loopback
 except ValueError:local=request.client.host=='testclient'
 if not local:raise HTTPException(403,'LOCAL_SERVICE_ONLY')
 origin=request.headers.get('origin')
 if origin and urlsplit(origin).hostname not in ('localhost','127.0.0.1','::1'):raise HTTPException(403,'CROSS_ORIGIN_DENIED')
 if request.headers.get('x-yanxu-internal')!='1':raise HTTPException(403,'INTERNAL_HEADER_REQUIRED')

class Input(BaseModel):model_config=ConfigDict(extra='forbid')
class Discovery(Input):kind:Literal['keyword','account'];target:str=Field(min_length=1,max_length=250)
class Note(Input):job_id:UUID;note_id:str|None=None;url:str;title:str|None=None;author_id:str|None=None;author_name:str|None=None;rank:int|None=Field(default=None,ge=1)
class Entity(Input):note_id:str
class Claim(Input):event_id:UUID
router=APIRouter(prefix='/internal',dependencies=[Depends(guard)])

@router.post('/discovery/jobs',status_code=202)
def discover(body:Discovery):
 if p.policy().get('saved_content_only'):raise HTTPException(409,'SAVED_CONTENT_ONLY_NO_NEW_DISCOVERY')
 if body.kind=='account':
  with s.db() as c:
   if not c.execute('SELECT 1 FROM source_accounts WHERE id=%s AND profile_url IS NOT NULL',(body.target,)).fetchone():raise HTTPException(422,'REGISTERED_ACCOUNT_REQUIRED')
 return {'job_id':s.enqueue(body.kind,body.target),'state':'QUEUED_NOT_EXECUTED'}

@router.get('/discovery/jobs/{job_id}')
def job(job_id:UUID):
 with s.db() as c:
  row=c.execute('SELECT id,kind,status,returned_count,unique_count,inserted_count,coverage_status,blocked_reason FROM collection_jobs WHERE id=%s',(job_id,)).fetchone()
  if not row:raise HTTPException(404,'JOB_NOT_FOUND')
  return row

@router.post('/notes/upsert')
def persist(body:Note):
 try:
  with s.db() as c:
   j=c.execute("SELECT * FROM collection_jobs WHERE id=%s AND kind IN ('keyword','account')",(body.job_id,)).fetchone()
   if not j:raise HTTPException(422,'DISCOVERY_JOB_REQUIRED')
   nid=p.persist_discovery(c,j,body.model_dump(exclude={'job_id','rank'}),body.rank)
  # A second transaction proves the first was committed.
  with s.db() as c:
   if not c.execute('SELECT 1 FROM raw_notes WHERE note_id=%s',(nid,)).fetchone():raise HTTPException(503,'PERSIST_COMMIT_FAILED')
  return {'note_id':nid,'state':'PERSISTED'}
 except ValueError as e:raise HTTPException(422,str(e))

@router.post('/notes/{note_id}/fetch',status_code=202)
def fetch(note_id:str):
 if p.policy().get('saved_content_only'):raise HTTPException(409,'SAVED_CONTENT_ONLY_NO_NEW_FETCH')
 with s.db() as c:
  n=c.execute('SELECT * FROM raw_notes WHERE note_id=%s',(note_id,)).fetchone()
  if not n:raise HTTPException(404,'NOTE_NOT_FOUND')
  if n['body']:return {'state':'ALREADY_OBTAINED_NO_REQUEST'}
  st=c.execute('SELECT status,reason FROM browser_state WHERE id=1').fetchone()
  if st and st['status']!='ready':return {'state':'ACCESS_PAUSED','reason':st['reason']}
  p.enqueue(c,note_id,'FETCH','fetch-v1')
  existing=c.execute('SELECT id,status FROM collection_jobs WHERE task_key=%s',('note:'+note_id,)).fetchone()
  if existing:return {'job_id':str(existing['id']),'state':'EXISTING_TASK_RETAINED','task_status':existing['status']}
  job_id=s.enqueue('detail',n['original_url'])
  c.execute("UPDATE collection_jobs SET task_key=coalesce(task_key,%s) WHERE id=%s",('note:'+note_id,job_id))
 return {'job_id':job_id,'state':'QUEUED_NOT_FETCHED'}

@router.post('/notes/{note_id}/extract',status_code=202)
def extract(note_id:str):
 with s.db() as c:
  n=c.execute('SELECT * FROM raw_notes WHERE note_id=%s',(note_id,)).fetchone()
  if not n:raise HTTPException(404,'NOTE_NOT_FOUND')
  if not n['body']:raise HTTPException(409,'BODY_REQUIRED')
  p.on_body(c,note_id)
 return {'state':'QUEUED_OR_ALREADY_EXTRACTED'}

@router.post('/entities/resolve',status_code=202)
def resolve(body:Entity):
 with s.db() as c:
  n=c.execute('SELECT content_hash FROM raw_notes WHERE note_id=%s',(body.note_id,)).fetchone()
  if not n:raise HTTPException(404,'NOTE_NOT_FOUND')
  p.enqueue(c,body.note_id,'UPSERT',n['content_hash']+':explicit-resolve-v1')
 return {'state':'QUEUED_RESOLUTION_IN_UPSERT','identity_verified':False}

@router.post('/claims/verify',status_code=202)
def verify(body:Claim):
 import verification_engine as v,verification_dispatch as d
 with s.db() as c:
  e=c.execute('SELECT * FROM candidate_events WHERE id=%s',(body.event_id,)).fetchone()
  if not e:raise HTTPException(404,'EVENT_NOT_FOUND')
  if not e['subject']:raise HTTPException(409,'NAMED_SUBJECT_REQUIRED')
  known=d.rules_for_subject(c,e['subject']) or {}
  wid=v.register_event(c,e,rules=known.get('source_rules',[]))
 return {'work_id':wid,'state':'ALREADY_VERIFIED' if wid is None else 'QUEUED_NOT_VERIFIED'}

@router.get('/pipeline/metrics')
def metrics():return p.metrics()

def install(app):app.include_router(router)
