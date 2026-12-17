"""Read-only L1/L2/L3 counts and auditable source-range coverage.

Local indexed counts never become the expected source population. Acquisition,
parse, semantic-analysis completion and code correspondence are separate fields.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter
from . import store
from .taxonomy import taxonomy

router=APIRouter(prefix='/api')
TARGET_START=date(2024,11,3)
TARGET_END=date(2026,11,2)
ROLES={
    'historical':'Historical Backfill Worker',
    'normalization':'Metadata Normalization Worker',
    'fulltext':'Full-text Processing Worker',
    'github':'GitHub Discovery Worker',
    'linking':'Research Linking Worker',
    'incremental':'Incremental Monitoring Worker',
}


def _paper_cte():
    # PostgreSQL's input validator prevents malformed source dates from turning a
    # read-only summary into a cast error. RSS announcement date is not a fallback.
    # Keep the materialized counting rows narrow: carrying c.* or full artifact
    # documents here detoasts and spills the entire metadata corpus every poll.
    return '''WITH base AS (
      SELECT c.id,c.candidate_key,c.status,s.candidate_id AS normalized_id,
        COALESCE(s.index_date,s.first_submitted_at) AS normalized_date,
        s.target_membership,s.submission_date_status,s.date_lower_bound,s.date_upper_bound,
        CASE WHEN s.candidate_id IS NULL
             THEN COALESCE(c.metadata->>'first_submitted_at',c.metadata->>'first_submission_date') END AS original_date,
        CASE WHEN s.candidate_id IS NOT NULL THEN s.relevance
             WHEN COALESCE(c.metadata->'categories','[]'::jsonb) ?| %s::text[] THEN 'core_in_scope'
             ELSE 'undetermined' END AS effective_relevance,
        a.kind AS artifact_kind,v.document->>'content_status' AS content_status,
        v.document->>'raw_path' IS NOT NULL AS has_raw_path,
        v.extraction->>'analysis_status' AS analysis_status,
        v.extraction->'coverage'->>'deep_analysis_complete' AS analysis_complete,
        COALESCE(v.document->'coverage'->>'truncated','false') AS content_truncated
      FROM research_candidates c
      LEFT JOIN paper_index_state s ON s.candidate_id=c.id
      LEFT JOIN research_artifacts a ON a.id=c.artifact_id
      LEFT JOIN artifact_versions v ON v.id=a.current_version
      WHERE c.kind='paper' AND NOT EXISTS(
        SELECT 1 FROM candidate_aliases ca WHERE ca.alias_candidate_id=c.id AND ca.status='resolved')
        AND NOT EXISTS(SELECT 1 FROM paper_work_aliases pwa WHERE pwa.alias_candidate_id=c.id AND pwa.status='resolved')
    ), dated AS (
      SELECT *,CASE WHEN normalized_id IS NOT NULL THEN normalized_date
         WHEN pg_input_is_valid(substring(original_date FROM 1 FOR 10),'date')
              AND original_date ~ '^\\d{4}-\\d{2}-\\d{2}'
         THEN substring(original_date FROM 1 FOR 10)::date ELSE NULL END AS first_date
      FROM base
    ), flags AS MATERIALIZED (
      SELECT normalized_id,submission_date_status,effective_relevance,first_date,date_lower_bound,content_status,
        COALESCE(daterange(COALESCE(date_lower_bound,first_date),COALESCE(date_upper_bound,first_date),'[]') <@ daterange(%s::date,%s::date,'[]'),false)
                  AND (normalized_id IS NULL OR target_membership='in_target') AS in_target,
        artifact_kind='paper' AND
          ((content_status IN ('fulltext_acquired','full_text','fulltext'))
           OR (content_status='parse_incomplete' AND has_raw_path)) AS has_fulltext,
        artifact_kind='paper' AND content_status IN ('fulltext_acquired','full_text','fulltext')
          AND analysis_status IN ('complete','completed','deep_analysis_complete','technical_analysis_complete')
          AND analysis_complete='true' AND content_truncated<>'true' AS deep_complete,
        EXISTS(SELECT 1 FROM paper_code_links l WHERE l.paper_key=dated.candidate_key
                AND l.status IN ('official_implementation','third_party_reproduction')) AS has_code_link,
        (status IN ('restricted','failed','access_restricted','fetch_failed','failed_fulltext')
         OR content_status IN ('access_restricted','failed','fetch_failed','unavailable','parse_incomplete')
         OR EXISTS(SELECT 1 FROM pipeline_queue pq WHERE pq.payload->>'candidate_id'=dated.id
                  AND pq.state IN ('retry_wait','failed','dead_letter','restricted'))
         OR EXISTS(SELECT 1 FROM research_jobs j WHERE j.scope->>'candidate_id'=dated.id
                  AND j.status IN ('retry_wait','failed','dead_letter'))) AS has_failure
      FROM dated
    )'''


def _paper_args():
    return (list(taxonomy()['core_categories']),TARGET_START,TARGET_END)


def _latest_campaign(campaign_id=None):
    if campaign_id:
        return store.one('SELECT * FROM historical_campaigns WHERE id=%s',(campaign_id,))
    return store.one('''SELECT * FROM historical_campaigns WHERE target_start=%s AND target_end=%s
                        ORDER BY created_at DESC LIMIT 1''',(TARGET_START,TARGET_END))


def _months(start,end):
    value=date(start.year,start.month,1)
    result=[]
    while value<=end:
        result.append(value.strftime('%Y-%m'))
        value=date(value.year+1,1,1) if value.month==12 else date(value.year,value.month+1,1)
    return result


def _partition_rows(campaign_id):
    if not campaign_id:
        return []
    return store.rows('''SELECT id,campaign_id,category,scope_type,set_spec,metadata_prefix,start_datestamp,end_datestamp,
      partition_kind,state,pages,records_seen,target_records,unmatched_records,parse_failures,deleted_records,
      source_total,denominator_basis,retry_count,token_restarts,next_run_at,heartbeat,error,
      first_response_date,last_response_date,pagination_complete,completed_at
      FROM historical_partitions WHERE campaign_id=%s ORDER BY category,start_datestamp''',(campaign_id,))


def _clean_complete(row):
    return row['state']=='completed' and row['pagination_complete'] and row['parse_failures']==0


def _coverage(campaign):
    rows=_partition_rows(campaign['id'] if campaign else None)
    if campaign and campaign.get('config',{}).get('bulk_bootstrap_asset'):
        # The background evaluator owns full archive/census identity validation.
        # HTTP reads its durable proof and invalidates stale passes conservatively.
        from .coverage_readmodel import build
        return build(campaign,rows)
    all_historical=[row for row in rows if row['partition_kind']=='historical']
    # OAI creation/modification cannot precede first submission for a target work.
    # Keep original older partition/checkpoint records, but they are not required
    # to establish this bounded submission window.
    preferred=campaign.get('config',{}).get('preferred_metadata_prefix') if campaign else None
    historical=[row for row in all_historical if row['end_datestamp']>=campaign['target_start'] and (not preferred or row['metadata_prefix']==preferred)]
    from .snapshot_tail import progress as snapshot_progress
    bulk=snapshot_progress(campaign) if campaign else {'configured':False,'passed':False}
    if bulk['configured']:
        tail_ids={r['partition_id'] for r in store.rows('SELECT partition_id FROM snapshot_oai_tails WHERE campaign_id=%s AND snapshot_id=%s',
                                                      (campaign['id'],bulk['snapshot_id']))}
        historical=[row for row in historical if row['id'] in tail_ids]
    complete=[row for row in historical if _clean_complete(row)]
    audits=store.rows('SELECT * FROM coverage_audits WHERE campaign_id=%s',(campaign['id'],)) if campaign else []
    target_start=campaign['target_start'] if campaign else TARGET_START
    target_end=campaign['target_end'] if campaign else TARGET_END
    months=_months(target_start,target_end)
    required_audit_months=sorted({months[0],months[len(months)//2],months[-1]})
    successful_audits=[row for row in audits if row['state'] in ('verified','completed') and row['checked_at'] and
        row['source_total'] is not None and not row['missing_ids'] and not row['error'] and
        row['source_total']==len(set(row['source_ids']))]
    audit_months=defaultdict(set)
    for row in successful_audits:
        audit_months[row['category']].update(_months(row['sample_start'],row['sample_end']))
    audit_ok=bool(audits) and len(successful_audits)==len(audits) and all(
        set(required_audit_months)<=audit_months[category] for category in {row['category'] for row in historical})
    source_total_known=bool(historical) and all(row['source_total'] is not None for row in historical)
    pagination_finished=bool(historical) and len(complete)==len(historical)
    # arXiv's modern OAI service normally omits totals. Exhausting its token chain
    # is reported separately and never converted into a numerical completeness %.
    from .submission_census import coverage_summary
    census=coverage_summary(campaign['id']) if campaign else {'verified_complete':False,'source_enumeration_complete':False,'source_reference_unique_total':None}
    acquisition_complete=bool(pagination_finished and (not bulk['configured'] or bulk['passed']))
    verified=bool(acquisition_complete and census['verified_complete'] and audit_ok)
    groups=defaultdict(list)
    for row in historical:
        groups[(row['category'],row['scope_type'],row['set_spec'])].append(row)
    categories=[]
    for key,items in sorted(groups.items()):
        known=all(row['source_total'] is not None for row in items)
        categories.append({'category':key[0],'scope_type':key[1],'set_spec':key[2],
            'total_partitions':len(items),'completed_partitions':sum(_clean_complete(row) for row in items),
            'state_counts':dict(Counter(row['state'] for row in items)),
            'records_seen':sum(row['records_seen'] for row in items),'target_records':sum(row['target_records'] for row in items),
            'parse_failures':sum(row['parse_failures'] for row in items),'deleted_records':sum(row['deleted_records'] for row in items),
            'source_total':sum(row['source_total'] for row in items) if known else None,
            'source_total_basis':'source-provided transport-record count; not expected unique target papers' if known else 'not_provided',
            'complete_coverage_verifiable':known and all(_clean_complete(row) for row in items) and audit_ok})
    remaining=[]
    for row in historical:
        if _clean_complete(row):
            continue
        key=(row['category'],row['set_spec'],row['metadata_prefix'])
        previous=remaining[-1] if remaining else None
        if previous and previous['_key']==key and previous['end_datestamp'] is not None and row['start_datestamp']<=previous['end_datestamp']+timedelta(days=1):
            previous['end_datestamp']=row['end_datestamp']
            previous['partition_count']+=1
            previous['state_counts'][row['state']]=previous['state_counts'].get(row['state'],0)+1
        else:
            remaining.append({'_key':key,'category':row['category'],'set_spec':row['set_spec'],'metadata_prefix':row['metadata_prefix'],
                'start_datestamp':row['start_datestamp'],'end_datestamp':row['end_datestamp'],
                'partition_count':1,'state_counts':{row['state']:1}})
    for item in remaining:
        item.pop('_key')
    return {'campaign_id':campaign['id'] if campaign else None,'target_start':target_start,'target_end':target_end,
        'harvest_cutoff':campaign['harvest_cutoff'] if campaign else None,
        'earliest_datestamp':campaign['earliest_datestamp'] if campaign else None,
        'status':campaign['status'] if campaign else 'not_configured',
        'verified_complete':verified,'pagination_complete':pagination_finished,
        'source_collection_complete':acquisition_complete,'official_snapshot_bootstrap':bulk,
        'acquisition_path':'official_snapshot_plus_oai_tail' if bulk['configured'] else 'full_oai_pagination',
        'complete_coverage_verifiable':bool(census['source_enumeration_complete']),
        'total_partitions':len(historical),'completed_partitions':len(complete),
        'original_planned_partitions':len(all_historical),'prior_window_partitions_retained':len(all_historical)-len(historical),
        'effective_datestamp_from':bulk.get('tail_from',target_start),
        'scope_basis':('Full official metadata archive plus conservative OAI tail; pages and transport counts below describe the tail. Independent whole-window source census and original v1 dates remain required. Earlier OAI checkpoints are retained.' if bulk['configured'] else
            'OAI record creation/modification is on or after first submission; harvest from target start through cutoff, then filter first submission. Earlier task records are retained, not deleted or counted as completed.'),
        'partitions_with_gaps':sum(row['state']=='completed_with_gaps' or row['parse_failures']>0 for row in historical),
        'source_total':sum(row['source_total'] for row in historical) if source_total_known else None,
        'target_expected_total':census.get('source_reference_unique_total'),
        'denominator_basis':'Independent submitted-date source ID census, reconciled to original v1 history; OAI transport totals remain separate and may be unknown',
        'submission_census':census,
        'records_seen':sum(row['records_seen'] for row in historical),'pages':sum(row['pages'] for row in historical),
        'target_records_observed':sum(row['target_records'] for row in historical),
        'parse_failures':sum(row['parse_failures'] for row in historical),
        'deleted_records':sum(row['deleted_records'] for row in historical),
        'remaining_datestamp_ranges':remaining,'categories':categories,
        'missing_target_months':[] if verified else months,
        'missing_target_months_basis':'Submission-month coverage remains unverified until source pagination and independent audit pass; not zero-paper months',
        'audits':{'total':len(audits),'successful':len(successful_audits),'required_strata_months':required_audit_months,
                  'passed_all_category_strata':audit_ok},
        'last_source_sync_at':max((row['last_response_date'] for row in rows if row['last_response_date']),default=None),
        'date_semantics':'Partition intervals are OAI record-update dates; target dates are first submission. They are not interchangeable.'}


def database_summary(*,background=False):
    from .coverage_readmodel import count_snapshot
    counts,counts_as_of,shared_count=count_snapshot(_paper_cte()+''' SELECT
      count(*) AS all_indexed_papers,
      count(*) FILTER(WHERE in_target) AS metadata_target_total,
      count(*) FILTER(WHERE in_target AND submission_date_status IN ('verified_v1_history','verified_submission_history','verified_snapshot_v1_history','verified_official_publication','verified_official_publication_interval')) AS target_verified_dates,
      count(*) FILTER(WHERE in_target AND COALESCE(submission_date_status,'unknown_date') NOT IN ('verified_v1_history','verified_submission_history','verified_snapshot_v1_history','verified_official_publication','verified_official_publication_interval')) AS target_dates_pending_verification,
      count(*) FILTER(WHERE in_target AND effective_relevance IN ('core_in_scope','matched_ai')) AS indexed_papers,
      count(*) FILTER(WHERE in_target AND effective_relevance NOT IN ('core_in_scope','matched_ai')) AS pending_relevance,
      count(*) FILTER(WHERE normalized_id IS NULL) AS pending_normalization,
      count(*) FILTER(WHERE first_date IS NULL AND date_lower_bound IS NULL) AS unknown_first_submission,
      count(*) FILTER(WHERE first_date IS NOT NULL AND NOT in_target) AS outside_target_window,
      count(*) FILTER(WHERE in_target AND has_fulltext) AS fulltext_papers,
      count(*) FILTER(WHERE has_fulltext) AS fulltext_papers_all_time,
      count(*) FILTER(WHERE in_target AND deep_complete) AS technical_analysis_complete,
      count(*) FILTER(WHERE deep_complete) AS technical_analysis_complete_all_time,
      count(*) FILTER(WHERE in_target AND has_code_link) AS code_linked_papers,
      count(*) FILTER(WHERE has_code_link) AS code_linked_papers_all_time,
      count(*) FILTER(WHERE in_target AND NOT COALESCE(deep_complete,false)) AS pending_papers,
      count(*) FILTER(WHERE in_target AND has_failure) AS restricted_failed,
      count(*) FILTER(WHERE in_target AND content_status='parse_incomplete') AS fulltext_parse_incomplete
      FROM flags''',_paper_args(),timeout_seconds=120 if background else 8)
    counts['historical']=_coverage(_latest_campaign())
    counts['counts_as_of']=counts_as_of
    counts['counts_snapshot_mode']='shared_inflight_readonly_query' if shared_count else 'readonly_query'
    counts['data_as_of']=store.timestamp()
    counts['scope_note']='Main cards cover 2024-11-03 through 2026-11-02 by arXiv first submission or evidenced precise official publication date for non-arXiv works. indexed_papers requires core/AI relevance; metadata_target_total retains undetermined research. Acquisition/analysis/pending/failure counts may overlap.'
    counts['analysis_boundary']='Extractive text, numeric candidates and README acquisition are not completed deep technical analysis; repositories never count as fulltext papers.'
    counts['identity_boundary']='Stable arXiv IDs and resolved exact-identifier aliases are counted once. Cross-source works lacking a shared identifier remain unresolved candidate identities, not proven unique works.'
    counts['paper_identity_resolution']=store.one("SELECT count(*) FILTER(WHERE status='resolved') AS resolved_aliases,count(*) FILTER(WHERE status='needs_review') AS review_aliases FROM paper_work_aliases")
    return counts


@router.get('/database-summary')
def database_summary_snapshot():
    from .summary_snapshot import read
    return read()

@router.get('/history/campaigns')
def campaigns():
    return {'items':store.rows('SELECT * FROM historical_campaigns ORDER BY created_at DESC'),'data_as_of':store.timestamp()}


@router.get('/history/acceptance')
def acceptance_status(campaign_id: str|None=None):
    from .acceptance import summary
    return summary(campaign_id)


@router.get('/history/partitions')
def partitions(campaign_id: str | None=None,state: str | None=None,category: str | None=None,
               page: int=1,offset: int | None=None,limit: int=100):
    size=min(500,max(1,limit))
    start=max(0,offset if offset is not None else (max(1,page)-1)*size)
    params=(campaign_id,campaign_id,state,state,category,category)
    where='(%s::text IS NULL OR campaign_id=%s) AND (%s::text IS NULL OR state=%s) AND (%s::text IS NULL OR category=%s)'
    return {'items':store.rows('SELECT * FROM historical_partitions WHERE '+where+' ORDER BY category,start_datestamp,id LIMIT %s OFFSET %s',params+(size,start)),
            'total':store.one('SELECT count(*) AS n FROM historical_partitions WHERE '+where,params)['n'],
            'offset':start,'limit':size,'data_as_of':store.timestamp()}


@router.get('/history/coverage')
def coverage(campaign_id: str | None=None):
    result=_coverage(_latest_campaign(campaign_id))
    result['data_as_of']=store.timestamp()
    return result


@router.get('/history/audits')
def audits(campaign_id: str | None=None,category: str | None=None,state: str | None=None,offset: int=0,limit: int=100):
    params=(campaign_id,campaign_id,category,category,state,state)
    where='(%s::text IS NULL OR campaign_id=%s) AND (%s::text IS NULL OR category=%s) AND (%s::text IS NULL OR state=%s)'
    return {'items':store.rows('SELECT * FROM coverage_audits WHERE '+where+' ORDER BY sample_start,category LIMIT %s OFFSET %s',params+(min(500,max(1,limit)),max(0,offset))),
            'total':store.one('SELECT count(*) AS n FROM coverage_audits WHERE '+where,params)['n'],'data_as_of':store.timestamp()}


@router.get('/source-capabilities')
def source_capabilities():
    return {'items':store.rows('SELECT * FROM source_capabilities ORDER BY id'),'data_as_of':store.timestamp(),
            'boundary':'Registration, searchable metadata, fulltext, structuring and healthy sustained updates are separate states'}


@router.get('/pipeline/status')
def pipeline_status():
    now=datetime.now(timezone.utc)
    runtime={row['id']:row for row in store.rows('SELECT * FROM service_runtime')}
    queue=store.rows('SELECT role,state,count(*) AS n,min(next_run_at) AS next_run_at FROM pipeline_queue GROUP BY role,state')
    partitions_by_state=store.rows('SELECT partition_kind,state,count(*) AS n,min(next_run_at) AS next_run_at FROM historical_partitions GROUP BY partition_kind,state')
    legacy=store.rows("SELECT COALESCE(processing_role,'legacy_unassigned') AS role,status,scope->>'provider' AS provider,count(*) AS n,min(next_run_at) AS next_run_at FROM research_jobs GROUP BY processing_role,status,scope->>'provider'")
    roles=[]
    for key,label in ROLES.items():
        instance=runtime.get(key)
        age=(now-instance['heartbeat'].astimezone(timezone.utc)).total_seconds() if instance and instance['heartbeat'] else None
        counts={row['state']:row['n'] for row in queue if row['role']==key}
        if key in ('historical','incremental'):
            wanted='historical' if key=='historical' else 'incremental'
            for row in partitions_by_state:
                if row['partition_kind']==wanted:
                    counts[row['state']]=counts.get(row['state'],0)+row['n']
        for row in legacy:
            if row['role']==key:
                counts[row['status']]=counts.get(row['status'],0)+row['n']
        roles.append({'role':key,'name':label,'runtime':instance,
            'heartbeat_age_seconds':round(age,1) if age is not None else None,
            'runtime_state':'recent_heartbeat' if age is not None and age<=120 else 'stale_heartbeat' if instance else 'not_started',
            'queue_states':counts,'heartbeat_is_not_data_production':True})
    return {'roles':roles,'pipeline_queue':queue,'historical_partition_states':partitions_by_state,'legacy_job_states':legacy,
            'last_pipeline_progress_at':store.one("SELECT max(created_at) AS at FROM pipeline_events WHERE stage IN ('page_persisted','metadata_normalized','content_persisted','proceedings_page','coverage_audit','paper_identities_resolved') AND state NOT IN ('failed','retry_wait','needs_review')")['at'],
            'last_pipeline_event_at':store.one('SELECT max(created_at) AS at FROM pipeline_events')['at'],
            'recent_events':store.rows('SELECT * FROM pipeline_events ORDER BY id DESC LIMIT 30'),
            'data_as_of':store.timestamp()}
