"""Read-only author profiles served from bounded materialized snapshots."""
from uuid import UUID
from fastapi import APIRouter,HTTPException,Query
from fastapi.responses import FileResponse
from . import store
from .author_radar import radar_data,companies
router=APIRouter()
def supplement(radar,extra):
    by={m['dimension_key']:m for m in extra}
    radar['dimensions']=[by.get(m['dimension_key'],m) if m['score'] is None else m for m in radar['dimensions']]
    radar['scored_count']=sum(m['score'] is not None for m in radar['dimensions'])
    return radar


@router.get('/authors')
def page():return FileResponse(store.ROOT/'web/authors.html')

@router.get('/api/authors')
def authors(q:str=Query('',max_length=120),topic:str=Query('',pattern='^(|rsi|robotics|science|kw_nlp|kw_ml|kw_graph|kw_robot|kw_vision|kw_llm|kw_health|kw_trust|kw_efficient)$'),paper_id:str=Query('',max_length=100),limit:int=Query(60,ge=1,le=100),offset:int=Query(0,ge=0,le=100000),cohort_key:str=Query('',pattern='^(|china50-20261113|china50-20261115)$')):
    keyword_topics={'kw_nlp': '自然语言处理（关键词初分）', 'kw_ml': '机器学习（关键词初分）', 'kw_graph': '图学习与数据挖掘（关键词初分）', 'kw_robot': '机器人（关键词初分）', 'kw_vision': '计算机视觉（关键词初分）', 'kw_llm': '语言模型（关键词初分）', 'kw_health': 'AI与医疗（关键词初分）', 'kw_trust': '可信AI（关键词初分）', 'kw_efficient': '高效AI（关键词初分）'}
    topic=keyword_topics.get(topic,topic)
    with store.connection() as c:
        c.execute("SET LOCAL statement_timeout='3s'")
        rows=c.execute('''SELECT a.*,s.updated_at AS snapshot_at,bs.published_count,bs.recent_count,bs.observed_count,bs.identity_completeness,obs.collected_at AS collected_at,obs.categories AS collected_categories,emp.field_value AS current_employment,emp.source_url AS employment_source_url,emp.source_type AS employment_source_type,emp.verification_status AS employment_verification_status,
          COALESCE(jsonb_array_length(s.document->'papers'),0) AS verified_papers,
          s.document->'evidence_completeness' AS evidence_completeness,
          s.document->'facts' AS facts,s.document->'metrics' AS base_metrics,
          jsonb_build_array(s.document->'papers'->0,s.document->'papers'->1,s.document->'papers'->2) AS representative_papers,
          jsonb_build_array(s.document->'collaborators'->0,s.document->'collaborators'->1,s.document->'collaborators'->2) AS collaborators,
          d.document->'sources' AS dd_sources,d.document->'evidence_completeness' AS dd_completeness,d.document->'collaborators' AS dd_collaborators,d.document->'historical_counts' AS historical_counts,d.document->'fields' AS dd_fields,d.document->'metrics' AS dd_metrics,
          d.document->'paper_reviews' AS dd_papers,d.published_at AS dd_at,d.acceptance_status AS dd_status
          FROM author_profiles a LEFT JOIN author_profile_snapshots s USING(author_id) LEFT JOIN author_collection_stats bs USING(author_id)
          LEFT JOIN LATERAL (SELECT document,published_at,acceptance_status FROM researcher_dd_reports
          WHERE author_id=a.author_id ORDER BY published_at DESC LIMIT 1) d ON true
          LEFT JOIN LATERAL (SELECT max(collected_at) collected_at,array_agg(DISTINCT split_part(field_name,'.',1)) categories FROM author_field_observations WHERE author_id=a.author_id AND verification_status IN ('source_supported','reviewed_existing')) obs ON true
          LEFT JOIN LATERAL (SELECT field_value,source_url,source_type,verification_status FROM author_field_observations WHERE author_id=a.author_id AND field_name='employment.current' AND verification_status IN ('source_supported','reviewed_existing') ORDER BY collected_at DESC LIMIT 1) emp ON true
          WHERE (%s='' OR EXISTS(SELECT 1 FROM author_research_cohorts cc WHERE cc.cohort_key=%s AND cc.document->'author_ids' ? a.author_id::text))
          AND (%s='' OR a.name ILIKE %s OR a.name_aliases::text ILIKE %s) AND (%s='' OR %s=ANY(a.research_topics))
          AND (%s='' OR EXISTS(SELECT 1 FROM author_papers p WHERE p.author_id=a.author_id AND p.paper_id=%s AND binding_status='confirmed'))
          ORDER BY COALESCE(bs.published_count,0) DESC,COALESCE(bs.recent_count,0) DESC,COALESCE(bs.identity_completeness,0) DESC,a.author_id LIMIT %s OFFSET %s''',
          (cohort_key,cohort_key,q,'%'+q+'%','%'+q+'%',topic,topic,paper_id,paper_id,limit+1,offset)).fetchall()
        has_more=len(rows)>limit
        rows=rows[:limit]
        total=c.execute("SELECT count(*) AS profiles,count(*) FILTER(WHERE identity_status='confirmed') AS confirmed FROM author_profiles").fetchone()
    cohort_row=store.one("SELECT document FROM author_research_cohorts WHERE cohort_key='rsi60'")
    cohort=cohort_row['document'] if cohort_row else None
    ranks={x['existing_author_id']:x for x in (cohort or {}).get('candidates',[]) if x.get('existing_author_id')}
    for r in rows:
        ranked=ranks.get(str(r['author_id']),{})
        r['rsi_candidate_count']=ranked.get('rsi_paper_count')
        r['rsi_rank']=ranked.get('rank')
    with store.connection() as c:
        supplements=c.execute('SELECT author_id,document FROM author_collection_scores WHERE author_id=ANY(%s::uuid[])',([str(r['author_id']) for r in rows],)).fetchall()
        external_previews=c.execute('''SELECT a.author_id,w.metadata FROM unnest(%s::uuid[]) AS a(author_id)
          CROSS JOIN LATERAL (SELECT metadata FROM author_external_works WHERE author_id=a.author_id AND binding_status='confirmed'
          ORDER BY metadata->>'publish_date' DESC NULLS LAST,work_key LIMIT 3) w''',([str(r['author_id']) for r in rows],)).fetchall()
    for r in rows:
        r['representative_papers']=[p for p in (r.get('representative_papers') or []) if isinstance(p,dict) and p.get('title')]
        if not r['representative_papers']:
            r['representative_papers']=[p['metadata'] for p in external_previews if p['author_id']==r['author_id']]
        r['collaborators']=[p for p in (r.get('collaborators') or []) if isinstance(p,dict)]
        r['radar']=radar_data(r.get('dd_metrics') or r.pop('base_metrics',[]),r.pop('dd_sources',None),r.get('dd_fields'),updated_at=r.get('dd_at') or r.get('snapshot_at'),completeness=r.get('dd_completeness') or r.get('evidence_completeness'))
        supplement(r['radar'],[x['document'] for x in supplements if x['author_id']==r['author_id']])
        r.pop('base_metrics',None)
        r['data_coverage']=round(100*(sum(k in ((r.get('collected_categories') or [])+(['assets'] if 'asset' in (r.get('collected_categories') or []) else [])) for k in ('education','employment','assets','company'))+int(bool(r.get('observed_count'))))/5)
        r['companies']=companies(r.get('facts'),r.get('dd_fields'))
        if r.get('dd_collaborators'):r['collaborators']=r.pop('dd_collaborators')[:3]
    cohort50=store.one("SELECT document FROM author_research_cohorts WHERE cohort_key=%s",(cohort_key or "china50-20261115",))
    return dict(items=rows,offset=offset,next_offset=offset+limit if has_more else None,counts=total,cohort=cohort,collection_cohort=cohort50['document'] if cohort50 else None,scope='已入库作者；待核验候选清单不等于已核验档案')

@router.get('/api/authors/{author_id}')
def detail(author_id:UUID):
    row=store.one('SELECT document,updated_at FROM author_profile_snapshots WHERE author_id=%s',(author_id,))
    if not row:raise HTTPException(404,'作者未入库或快照正在生成')
    dd=store.one('SELECT document,published_at FROM researcher_dd_reports WHERE author_id=%s ORDER BY published_at DESC LIMIT 1',(author_id,))
    if dd:
        doc=dd['document']
        # Source archives stay in the database; API returns evidence excerpts, not entire PDFs.
        doc['sources']={k:{f:v for f,v in s.items() if f not in ('text','archive_file')} for k,s in doc['sources'].items()}
        row['document']['due_diligence']=doc
    doc=row['document'];d=doc.get('due_diligence') or {}
    # New source-supported bibliography must remain visible after a DD report exists.
    with store.connection() as c:
        c.execute("SET LOCAL statement_timeout='3s'")
        external=c.execute("SELECT metadata FROM author_external_works WHERE author_id=%s AND binding_status='confirmed' ORDER BY metadata->>'year' DESC NULLS LAST,work_key LIMIT 300",(author_id,)).fetchall()
        external_total=c.execute("SELECT count(*) AS n FROM author_external_works WHERE author_id=%s AND binding_status='confirmed'",(author_id,)).fetchone()['n']
    doc['external_bibliography']={'total':external_total,'loaded':len(external),'next_offset':len(external) if len(external)<external_total else None}
    doc['papers'] += [r['metadata'] for r in external]
    doc['radar']=radar_data(d.get('metrics') or doc.get('metrics'),d.get('sources'),d.get('fields'),doc.get('evidence'),d.get('evaluated_at') or row['updated_at'],d.get('evidence_completeness') or doc.get('evidence_completeness'))
    with store.connection() as c:
        c.execute("SET LOCAL statement_timeout='3s'")
        doc['collected_fields']=c.execute('SELECT field_name,field_value,source_url,source_type,collected_at,verification_status,quote FROM author_field_observations WHERE author_id=%s AND verification_status NOT LIKE %s ORDER BY collected_at DESC,field_name LIMIT 300',(author_id,'superseded%')).fetchall()
        doc['collection_stats']=c.execute('SELECT * FROM author_collection_stats WHERE author_id=%s',(author_id,)).fetchone()
    with store.connection() as c:
        extra=c.execute('SELECT document FROM author_collection_scores WHERE author_id=%s',(author_id,)).fetchall()
        gaps=c.execute('SELECT document FROM author_dimension_gap_reviews WHERE author_id=%s',(author_id,)).fetchall()
    supplement(doc['radar'],[x['document'] for x in extra])
    # A later numeric score always wins over an earlier gap review.
    supplement(doc['radar'],[x['document'] for x in gaps])
    current=next((f for f in doc['collected_fields'] if f['field_name']=='employment.current' and f['verification_status'] in ('source_supported','reviewed_existing')),None)
    doc['current_employment']=current
    doc['metrics']=doc['radar']['dimensions']
    doc['companies']=companies(doc.get('facts'),d.get('fields'))
    return row

@router.get('/api/author-evidence/{evidence_id}')
def proof(evidence_id:UUID):
    row=store.one('SELECT evidence_id,source_url,checked_at,quote,source_claim_type,source_sha256,source_review_status FROM author_evidence WHERE evidence_id=%s',(evidence_id,))
    if not row:raise HTTPException(404,'证据不存在')
    return row

@router.get('/api/author-collection/summary')
def collection_summary():
    from .author_batch import statistics
    return statistics()

@router.get('/api/authors/{author_id}/papers')
def external_papers(author_id:UUID,offset:int=Query(0,ge=0),limit:int=Query(100,ge=1,le=100)):
    with store.connection() as c:
        c.execute("SET LOCAL statement_timeout='3s'")
        if not c.execute('SELECT 1 FROM author_profiles WHERE author_id=%s',(author_id,)).fetchone():
            raise HTTPException(404,'作者不存在')
        total=c.execute("SELECT count(*) AS n FROM author_external_works WHERE author_id=%s AND binding_status='confirmed'",(author_id,)).fetchone()['n']
        rows=c.execute("SELECT work_key,metadata FROM author_external_works WHERE author_id=%s AND binding_status='confirmed' ORDER BY metadata->>'year' DESC NULLS LAST,work_key LIMIT %s OFFSET %s",(author_id,limit,offset)).fetchall()
    return dict(items=[r['metadata'] for r in rows],work_keys=[r['work_key'] for r in rows],total=total,offset=offset,next_offset=offset+len(rows) if rows and offset+len(rows)<total else None,scope='仅已确认归属的外部目录记录；发表状态单独展示')
