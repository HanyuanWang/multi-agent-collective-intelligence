"""Explicit external supplementation and read-only sourced relation views."""
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from . import topic_discovery as discovery
from .preanalysis_api import public_value

router = APIRouter(prefix='/api/topic-search', tags=['topic-discovery'])


class DiscoveryRequest(BaseModel):
    query: str = Field(default='', max_length=500)
    topic_id: str | None = Field(default=None, max_length=128)
    latest: bool = False
    min_local_results: int = Field(default=20, ge=1, le=100)
    max_results: int = Field(default=5, ge=1, le=10)
    candidate_id: str | None = Field(default=None, pattern=r'^[A-Za-z0-9_-]{1,128}$')


@router.post('/discover')
def discover(request: DiscoveryRequest):
    try:
        return public_value(discovery.enqueue(**request.model_dump()))
    except ValueError as exc:
        raise HTTPException(404 if str(exc) == 'paper_not_found' else 400, str(exc)) from exc


@router.get('/jobs/{job_id}')
def job_status(job_id: str):
    result = discovery.job_status(job_id)
    if not result:
        raise HTTPException(404, '外部补充任务不存在')
    return public_value(result)


@router.get('/papers/{candidate_id}/relations')
def relations(candidate_id: str, limit: int = Query(default=50, ge=1, le=200)):
    result = discovery.relations(candidate_id, limit)
    if result is None:
        raise HTTPException(404, '论文不存在')
    return public_value(result)
