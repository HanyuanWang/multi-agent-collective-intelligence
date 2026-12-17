"""Structured monitoring data APIs; no new presentation layer."""
from typing import Annotated, Literal
from fastapi import APIRouter, HTTPException, Query
from psycopg.errors import QueryCanceled
from pydantic import BaseModel, Field
from psycopg.types.json import Jsonb
from . import monitor_store as ms, store

router = APIRouter(prefix='/api')
PROVIDERS = {'arxiv_api','arxiv_rss','github_repository','github_organization','github_search','official_publications'}


class Subscription(BaseModel):
    name: str = Field(max_length=200)
    provider: str
    config: dict
    interval_seconds: int = Field(default=86400, ge=60, le=2592000)
    source_id: str | None = None


@router.post('/monitors', status_code=201)
def register(body: Subscription):
    if body.provider not in PROVIDERS:
        raise HTTPException(422, 'Unknown monitor provider')
    if body.source_id:
        source = store.one('SELECT config FROM source_registry WHERE id=%s', (body.source_id,))
        if not source or source['config']['owner_agent'] != 'research-technology':
            raise HTTPException(422, 'Source is not owned by research Agent')
    if len(str(body.config)) > 20000:
        raise HTTPException(422, 'Configuration too large')
    return ms.register(body.name, body.provider, body.config, body.interval_seconds, body.source_id)


@router.get('/monitors')
def monitors():
    return {'items': store.rows('SELECT * FROM monitor_subscriptions ORDER BY created_at'), 'data_as_of': store.timestamp()}


@router.get('/monitors/{monitor_id}')
def monitor(monitor_id: str):
    row = store.one('SELECT * FROM monitor_subscriptions WHERE id=%s', (monitor_id,))
    if not row:
        raise HTTPException(404)
    row['runs'] = store.rows('SELECT * FROM monitor_runs WHERE monitor_id=%s ORDER BY created_at DESC LIMIT 50', (monitor_id,))
    return row


@router.post('/monitors/{monitor_id}/check')
def check(monitor_id: str):
    # An existing active sweep is resumed, never superseded or deleted.
    row = store.one('UPDATE monitor_subscriptions SET next_due_at=now() WHERE id=%s RETURNING *', (monitor_id,))
    if not row:
        raise HTTPException(404)
    if row['active_job_id']:
        task = store.job(row['active_job_id'])
        if task['status'] in ('paused','dead_letter','failed'):
            store.control(task['id'], 'resume')
    ms.schedule_due(priority_id=monitor_id)
    row = store.one('SELECT * FROM monitor_subscriptions WHERE id=%s', (monitor_id,))
    if row['active_job_id']:
        # Manual checks are foreground requests; do not change retry deadlines or
        # discard the existing sweep. Record the scheduling change explicitly.
        promoted = store.one("UPDATE research_jobs SET mode='on_demand' WHERE id=%s AND status IN ('queued','retry_wait') RETURNING id,stage",
                             (row['active_job_id'],))
        if promoted:
            store.event(promoted['id'], promoted['stage'], 'manual_check_requested',
                        '人工检查请求提高调度优先级；沿用游标并保留上游重试时间')
    return row


SearchQuery = Annotated[str, Query(max_length=500)]
SearchField = Literal['all', 'title', 'author', 'identifier']
SearchSort = Literal['relevance', 'newest', 'oldest', 'updated']
SearchStage = Literal['all', 'metadata', 'fulltext', 'analyzed', 'code']


@router.get('/candidates')
def candidates(q: SearchQuery = '', kind: str | None = None, offset: int = 0, limit: int = 50,
               start_date: str | None = None, end_date: str | None = None,
               include_unknown_dates: bool = False, field: SearchField = 'all',
               sort: SearchSort = 'relevance', category: str | None = None,
               stage: SearchStage = 'all'):
    from .research_search import search
    try:
        return search(q, None if kind == 'all' else kind, offset, limit, start_date, end_date,
                      include_unknown_dates=include_unknown_dates,
                      field=field, sort=sort, category=category, stage=stage)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except QueryCanceled as exc:
        raise HTTPException(503, '本次搜索超时，结果尚未返回。请重试或调整筛选条件。',
                            headers={'Retry-After': '3'}) from exc


def _legacy_candidate_search(q,kind,offset,limit,start_date,end_date):
    from datetime import date
    try:
        if start_date:date.fromisoformat(start_date)
        if end_date:date.fromisoformat(end_date)
    except ValueError:
        raise HTTPException(422,'Date filter must be YYYY-MM-DD')
    args = ('%' + q[:500] + '%', '%' + q[:500] + '%', kind, kind,start_date,start_date,end_date,end_date)
    original="COALESCE(c.metadata->>'first_submitted_at',c.metadata->>'first_submission_date')"
    first="COALESCE(s.index_date,s.first_submitted_at,CASE WHEN pg_input_is_valid(substring("+original+" FROM 1 FOR 10),'date') THEN substring("+original+" FROM 1 FOR 10)::date ELSE NULL END)"
    where = '''(title ILIKE %s OR metadata::text ILIKE %s) AND (%s::text IS NULL OR kind=%s)
               AND NOT EXISTS(SELECT 1 FROM candidate_aliases a WHERE a.alias_candidate_id=c.id AND a.status='resolved')
                 AND NOT EXISTS(SELECT 1 FROM paper_work_aliases pwa WHERE pwa.alias_candidate_id=c.id AND pwa.status='resolved')
               AND (%s::date IS NULL OR '''+first+'''>=%s::date) AND (%s::date IS NULL OR '''+first+'''<=%s::date)'''
    origin=' FROM research_candidates c LEFT JOIN paper_index_state s ON s.candidate_id=c.id WHERE '
    return {'items': store.rows('SELECT c.*,s.relevance AS taxonomy_relevance,s.first_submitted_at AS normalized_first_submitted_at,s.index_date,s.date_basis,s.date_precision'+origin + where + ' ORDER BY last_seen_at DESC LIMIT %s OFFSET %s',
                                args + (min(200, max(1, limit)), max(0, offset))),
            'total': store.one('SELECT count(*) AS n'+origin + where, args)['n'],
            'date_filter':{'first_submission_start':start_date,'first_submission_end':end_date,'unknown_dates_excluded_when_filtering':bool(start_date or end_date)},
            'data_as_of': store.timestamp(), 'analysis_boundary': 'Metadata discovery is not fulltext analysis'}


@router.get('/papers')
def papers(q: SearchQuery = '', offset: int = 0, limit: int = 50,
           start_date: str | None = None, end_date: str | None = None,
           include_unknown_dates: bool = False, field: SearchField = 'all',
           sort: SearchSort = 'relevance', category: str | None = None,
           stage: SearchStage = 'all'):
    return candidates(q, 'paper', offset, limit, start_date, end_date,
                      include_unknown_dates, field, sort, category, stage)


@router.get('/research-results')
def research_results(q: SearchQuery = '', offset: int = 0, limit: int = 50,
                     start_date: str | None = None, end_date: str | None = None,
                     include_unknown_dates: bool = False, field: SearchField = 'all',
                     sort: SearchSort = 'relevance', category: str | None = None,
                     stage: SearchStage = 'all', kind: str = 'research'):
    return candidates(q, kind, offset, limit, start_date, end_date,
                      include_unknown_dates, field, sort, category, stage)


@router.get('/repositories')
def repositories(q: str = '', offset: int = 0, limit: int = 50):
    return candidates(q, 'repository', offset, limit)


@router.get('/model-dataset-links')
def model_dataset_links(q: str = '', offset: int = 0, limit: int = 50):
    result = candidates(q, 'model_or_dataset', offset, limit)
    result['verification_status'] = 'Explicit links only; model/dataset cards, version and licenses need further acquisition'
    return result


@router.get('/candidates/{candidate_id}')
def candidate(candidate_id: str):
    row = store.one('SELECT * FROM research_candidates WHERE id=%s', (candidate_id,))
    if not row:
        raise HTTPException(404)
    row['versions'] = store.rows('SELECT * FROM candidate_versions WHERE candidate_id=%s ORDER BY discovered_at DESC', (candidate_id,))
    row['alias_resolution']=store.one('SELECT * FROM candidate_aliases WHERE alias_candidate_id=%s',(candidate_id,))
    row['resolved_url_aliases']=store.rows('SELECT * FROM candidate_aliases WHERE canonical_candidate_id=%s',(candidate_id,))
    row['observations'] = store.rows('SELECT * FROM candidate_observations WHERE candidate_id=%s ORDER BY created_at DESC LIMIT 100', (candidate_id,))
    row['taxonomy_labels']=store.rows('SELECT * FROM paper_topics WHERE candidate_id=%s ORDER BY created_at DESC',(candidate_id,))
    row['index_state']=store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s',(candidate_id,))
    row['paper_work_aliases']=store.rows('SELECT * FROM paper_work_aliases WHERE alias_candidate_id=%s OR canonical_candidate_id=%s',(candidate_id,candidate_id))
    row['paper_identifier_evidence']=store.rows('SELECT * FROM paper_identifier_claims WHERE candidate_id=%s',(candidate_id,))
    row['entities'] = store.rows('''SELECT e.*,r.relation_type,r.status,r.evidence FROM research_entity_evidence r
                                   JOIN research_entities e ON e.id=r.entity_id WHERE r.candidate_id=%s''', (candidate_id,))
    return row


@router.get('/monitor-events')
def events(event_type: str | None = None, offset: int = 0):
    return {'items': store.rows('''SELECT * FROM monitor_change_events WHERE %s::text IS NULL OR event_type=%s
                  ORDER BY observed_at DESC LIMIT 100 OFFSET %s''', (event_type, event_type, max(0,offset))), 'data_as_of': store.timestamp()}


@router.get('/repository-snapshots')
def snapshots():
    return {'items': store.rows("SELECT * FROM monitor_snapshots WHERE subject_key LIKE 'github:%%' ORDER BY observed_at DESC LIMIT 100"), 'data_as_of': store.timestamp()}


@router.get('/repositories/{repository_id}/releases')
def releases(repository_id: int):
    row = store.one('SELECT * FROM monitor_snapshots WHERE subject_key=%s ORDER BY last_seen_at DESC LIMIT 1', ('github:'+str(repository_id),))
    if not row:
        raise HTTPException(404)
    return {'items': list(row['data'].get('releases',{}).values()),
            'tags': list(row['data'].get('tags',{}).values()),
            'repository_version': row['data'].get('commit_sha'), 'snapshot_id':row['id'],
            'source_url':row['source_url'], 'observed_at':row['data'].get('observed_at') or row['observed_at'],
            'coverage':row['data'].get('coverage'), 'data_origin':'official GitHub API release/tag metadata',
            'independent_reproduction':False}


@router.get('/paper-code-links')
def links():
    return {'items': store.rows('SELECT * FROM paper_code_links ORDER BY created_at DESC LIMIT 200'), 'data_as_of': store.timestamp()}


@router.get('/paper-code-links/{link_id}/history')
def link_history(link_id: str):
    return {'items':store.rows('SELECT * FROM paper_code_assessments WHERE link_id=%s ORDER BY created_at', (link_id,)),
            'data_as_of':store.timestamp(),'boundary':'All prior assessments and source evidence retained'}


@router.get('/technical-routes')
def routes():
    return {'classification_labels':store.rows("SELECT * FROM research_entities WHERE entity_type='classification' ORDER BY name"),
            'method_evidence':store.rows("SELECT * FROM technical_findings WHERE kind='method' ORDER BY id LIMIT 100"),
            'route_relationships':[],'status':'Source classifications and method evidence; curated route inheritance/replacement not yet verified',
            'data_as_of':store.timestamp()}


@router.get('/research-entities')
def entities(entity_type: str | None = None):
    return {'items': store.rows('SELECT * FROM research_entities WHERE %s::text IS NULL OR entity_type=%s ORDER BY created_at DESC LIMIT 200', (entity_type,entity_type)), 'data_as_of': store.timestamp()}


@router.get('/company-research/{entity_id}')
def company(entity_id: str):
    rows = store.rows('''SELECT r.*,c.title,c.candidate_key FROM research_entity_evidence r
        JOIN research_candidates c ON c.id=r.candidate_id WHERE r.entity_id=%s''', (entity_id,))
    return {'relations': rows, 'confirmed_research_count': len({r['candidate_id'] for r in rows if r['status']=='confirmed'}),
            'coverage': 'not_exhaustive', 'missing_research_is_not_zero_total': True,
            'count_basis': 'Only explicitly confirmed relation records; no author-name or IP inference', 'data_as_of': store.timestamp()}


@router.get('/monitor-coverage')
def coverage():
    return {'data_as_of': store.timestamp(), 'window': 'past_24_hours',
            'subscriptions': store.rows('SELECT provider,count(*) AS configured,count(*) FILTER(WHERE enabled) AS enabled,count(*) FILTER(WHERE last_success_at>=now()-interval \'24 hours\') AS checked_successfully FROM monitor_subscriptions GROUP BY provider'),
            'owned_whitelist': store.one("""SELECT count(*) AS denominator FROM source_registry WHERE config->>'owner_agent'='research-technology'"""),
            'whitelist_monitored': store.one('SELECT count(DISTINCT source_id) AS numerator FROM monitor_subscriptions WHERE enabled AND source_id IS NOT NULL'),
            'failures': store.rows('SELECT id,name,provider,last_error,coverage FROM monitor_subscriptions WHERE last_error IS NOT NULL'),
            'boundaries': ['RSS covers only upstream feed window, not all history', 'API update windows overlap; moving offsets and identity ambiguity remain disclosed',
                           'Institution publication crawling has explicit depth/page bounds', 'Numeric candidates require table/condition review; no independent reproduction claim']}
