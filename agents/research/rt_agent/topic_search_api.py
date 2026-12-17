"""Read-only topic retrieval routes; existing literal search remains available."""
from datetime import date
from typing import Literal
import sqlite3
from fastapi import APIRouter,HTTPException,Query
from . import topic_search
from .preanalysis_api import public_value

router=APIRouter(prefix='/api/topic-search',tags=['topic-retrieval'])
ID=r'^[A-Za-z0-9_-]{1,128}$'

def _read(call):
    try:
        result=call()
        if isinstance(result,dict) and result.get('state')=='index_not_ready':
            raise HTTPException(503,'主题索引尚未就绪，索引任务完成后可查询。')
        return public_value(result)
    except FileNotFoundError as exc:
        raise HTTPException(503,'主题索引尚未就绪，索引任务完成后可查询。') from exc
    except sqlite3.OperationalError as exc:
        raise HTTPException(503,'主题索引暂时不可用，请稍后重试。') from exc
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc

@router.get('/topics')
def topics():
    return _read(topic_search.catalog)

@router.get('/status')
def status():
    return _read(topic_search.status)

@router.get('/resolve')
def resolve(q:str=Query(min_length=1,max_length=500),topic_id:str|None=Query(default=None,max_length=100)):
    return _read(lambda:topic_search.resolve_query(q,topic_id=topic_id))

def date_bounds(start_date,end_date,year):
    for value in (start_date,end_date):
        if value:date.fromisoformat(value)
    if year:
        start_date=max(start_date or f'{year}-01-01',f'{year}-01-01')
        end_date=min(end_date or f'{year}-12-31',f'{year}-12-31')
    if start_date and end_date and start_date>end_date:raise ValueError('年份与日期范围没有交集。')
    return start_date,end_date

@router.get('/search')
def search(q:str=Query(default='',max_length=500),topic_id:str|None=Query(default=None,max_length=100),
           offset:int=Query(default=0,ge=0,le=100000),limit:int=Query(default=50,ge=1,le=100),
           start_date:str|None=None,end_date:str|None=None,year:int|None=Query(default=None,ge=1900,le=2200),
           subtopic:str|None=Query(default=None,max_length=100),min_citations:int|None=Query(default=None,ge=0),
           sort:Literal['relevance','newest','oldest','updated','citations']='relevance',
           kind:Literal['all','paper','research','research_output']='research',
           category:str|None=Query(default=None,max_length=50),
           stage:Literal['all','metadata','fulltext','analyzed','code']='all',include_unknown_dates:bool=False):
    def run():
        start,end=date_bounds(start_date,end_date,year)
        return topic_search.search(query=q,topic_id=topic_id,offset=offset,limit=limit,
            start_date=start,end_date=end,subtopic=subtopic,min_citations=min_citations,
            sort=sort,kind=kind,category=category,stage=stage,include_unknown_dates=include_unknown_dates)
    return _read(run)

@router.get('/papers/{candidate_id}/similar')
def similar(candidate_id:str,limit:int=Query(default=10,ge=1,le=50)):
    import re
    if not re.fullmatch(ID,candidate_id):raise HTTPException(422,'研究记录标识不合法。')
    return _read(lambda:topic_search.similar(candidate_id,limit=limit))
