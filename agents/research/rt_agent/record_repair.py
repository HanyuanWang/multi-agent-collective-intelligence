"""Specific original-version proofs behind only the selected active bulk path."""
from psycopg.types.json import Jsonb
from . import history,oai,store,paper_dedup,acquisition,official_abs_history

STRONG=('verified_v1_history','verified_submission_history','verified_snapshot_v1_history')
CLAIMABLE=('queued','running','retry_wait','budget_wait','waiting_children')


def _strong(conn,ids):
    return {r['candidate_key'][6:] for r in conn.execute('''SELECT c.candidate_key FROM research_candidates c
      JOIN paper_index_state s ON s.candidate_id=c.id WHERE c.candidate_key=ANY(%s)
      AND s.normalization_status='normalized' AND s.submission_date_status=ANY(%s)
      AND s.first_submitted_at IS NOT NULL AND NULLIF(btrim(s.submission_date_evidence->>'source_url'),'') IS NOT NULL''',
      (['arxiv:'+value for value in ids],list(STRONG))).fetchall()}


def _finish(conn,live,state,cursor,error=None,delay=0,details=None):
    conn.execute('''UPDATE pipeline_queue SET state=%s,cursor=%s,error=%s,claimed_by=NULL,heartbeat=now(),
      next_run_at=now()+(%s*interval '1 second'),completed_at=CASE WHEN %s='completed' THEN now() ELSE NULL END WHERE id=%s''',
      (state,Jsonb(cursor),Jsonb(error) if error else None,delay,state,live['id']))
    conn.execute('''INSERT INTO pipeline_events(task_id,role,stage,state,details)
      VALUES(%s,'historical','original_submission_record',%s,%s)''',
      (live['id'],state,Jsonb(dict(details or {},previous_error=live.get('error'),cursor=cursor))))


def _active_bulk(conn,payload):
    campaign_id=payload.get('campaign_id')
    if payload.get('census_id'):
        reference=conn.execute('SELECT campaign_id FROM submission_census_scopes WHERE id=%s',(payload['census_id'],)).fetchone()
        if reference:campaign_id=reference['campaign_id']
    selected=conn.execute('''SELECT p.id,p.campaign_id FROM historical_partitions p
      JOIN historical_campaigns c ON c.id=p.campaign_id WHERE p.partition_kind='historical'
      AND p.metadata_prefix='arXivRaw' AND p.metadata_prefix=COALESCE(c.config->>'preferred_metadata_prefix',p.metadata_prefix)
      AND p.end_datestamp>=c.target_start AND (%s::text IS NULL OR p.campaign_id=%s)
      AND (c.config->>'bulk_bootstrap_asset' IS NULL OR EXISTS(SELECT 1 FROM snapshot_oai_tails t
        WHERE t.partition_id=p.id AND t.snapshot_id=c.config->>'bulk_bootstrap_asset'))
      AND p.state IN ('queued','running','retry_wait','budget_wait')
      AND NOT(p.pagination_complete AND p.state='completed')''',(campaign_id,campaign_id)).fetchall()
    # Completed selected partitions still may have an uncommitted metadata
    # handoff. Excluded fallback partitions must not re-enter through this join.
    pending_tail=conn.execute('''WITH selected AS (
      SELECT p.id FROM historical_partitions p JOIN historical_campaigns c ON c.id=p.campaign_id
      WHERE p.partition_kind='historical' AND p.metadata_prefix='arXivRaw'
        AND p.metadata_prefix=COALESCE(c.config->>'preferred_metadata_prefix',p.metadata_prefix)
        AND p.end_datestamp>=c.target_start AND (%s::text IS NULL OR p.campaign_id=%s)
        AND (c.config->>'bulk_bootstrap_asset' IS NULL OR EXISTS(SELECT 1 FROM snapshot_oai_tails t
          WHERE t.partition_id=p.id AND t.snapshot_id=c.config->>'bulk_bootstrap_asset'))
      ), affected AS (
        SELECT q.id FROM selected p JOIN pipeline_queue q ON q.payload->>'partition_id'=p.id WHERE q.role='normalization'
        UNION SELECT q.id FROM selected p JOIN harvest_pages h ON h.partition_id=p.id
          JOIN pipeline_queue q ON q.payload->>'page_id'=h.id WHERE q.role='normalization'
      ) SELECT count(*) n FROM affected a JOIN pipeline_queue q ON q.id=a.id WHERE q.state<>'completed' ''',
      (campaign_id,campaign_id)).fetchone()['n']
    campaigns=conn.execute("SELECT * FROM historical_campaigns WHERE config->>'bulk_bootstrap_asset' IS NOT NULL AND (%s::text IS NULL OR id=%s)",
      (campaign_id,campaign_id)).fetchall()
    pending_l1=pending_scans=0;reviews=[]
    for campaign in campaigns:
        asset_id=campaign['config']['bulk_bootstrap_asset']
        pending_l1+=conn.execute("SELECT count(*) n FROM pipeline_queue WHERE kind='bulk_metadata_page' AND payload->>'snapshot_id'=%s AND state<>'completed'",(asset_id,)).fetchone()['n']
        scan=conn.execute('SELECT * FROM bulk_snapshot_scans WHERE snapshot_id=%s ORDER BY completed_at DESC NULLS LAST LIMIT 1',(asset_id,)).fetchone()
        if not scan or scan['state'] in ('queued','running','retry_wait','budget_wait','paused'):
            pending_scans+=1
        elif scan['state']=='completed_with_gaps':
            from .snapshot_tail import scan_readiness
            asset=conn.execute('SELECT * FROM bulk_snapshot_assets WHERE id=%s',(asset_id,)).fetchone()
            # Finished source anomalies remain visible; an approved unrelated
            # duplicate review is not an unfinished bulk task.
            reviews.append({'snapshot_id':asset_id,'ready':scan_readiness(campaign,asset,scan)['ready']})
    return {'remaining_raw_partitions':len(selected),'pending_tail_metadata':pending_tail,
            'pending_bulk_metadata':pending_l1,'pending_bulk_scans':pending_scans,'finished_source_reviews':reviews}


def _children(conn,task_id,ids):
    return conn.execute('''SELECT id,state,payload FROM pipeline_queue WHERE identity_key=ANY(%s)''',
      (['record-repair:'+task_id+':'+value for value in ids],)).fetchall()

def process(task):
    with store.connection() as conn:
        live=conn.execute('SELECT * FROM pipeline_queue WHERE id=%s FOR UPDATE',(task['id'],)).fetchone()
        if not live:raise ValueError('Original-submission repair task is missing')
        if live['state'] not in CLAIMABLE:return {'state':live['state'],'unchanged':True}
        payload=live['payload'];ids=payload['ids'];cursor=dict(live['cursor']);offset=int(cursor.get('offset',0))
        if not isinstance(ids,list) or not all(isinstance(value,str) and paper_dedup.normalize_arxiv(value)==value for value in ids):
            raise ValueError('Repair IDs must be explicit canonical arXiv identities')
        if not 0<=offset<=len(ids):raise ValueError('Original-submission repair cursor is outside its source IDs')
        strong=_strong(conn,ids)
        if all(value in strong for value in ids):
            cursor['offset']=len(ids);_finish(conn,live,'completed',cursor,details={'all_requested_dates_verified':True})
            return {'state':'completed','offset':len(ids)}
        while offset<len(ids) and ids[offset] in strong:offset+=1
        cursor['offset']=offset
        if offset==len(ids):
            children=_children(conn,live['id'],ids)
            waiting=any(child['state']!='completed' for child in children)
            state='waiting_children' if waiting else 'needs_review'
            error={'code':'awaiting_version_history_normalization' if waiting else 'version_history_not_verified_after_normalization',
                   'unverified_ids':[value for value in ids if value not in strong]}
            _finish(conn,live,state,cursor,error,30 if waiting else 0)
            return {'state':state,'offset':offset}
        if not payload.get('force'):
            pending=_active_bulk(conn,payload)
            if any(pending[key] for key in ('remaining_raw_partitions','pending_tail_metadata','pending_bulk_metadata','pending_bulk_scans')):
                _finish(conn,live,'retry_wait',cursor,dict(code='prefer_bulk_version_history',**pending),120)
                return {'state':'retry_wait','offset':offset,'pending':pending}
        requested=ids[offset];original_cursor=dict(live['cursor'])
    # The official GetRecord transport already owns the shared 3.1s arXiv
    # provider limit/cooldown; never create an independent burst loop here.
    try:
        try:found=oai.fetch_record(requested,'arXivRaw')
        except acquisition.AcquisitionError as error:
            if (payload.get('official_abs_history_fallback',True) is not True
                    or not official_abs_history.eligible_transport_failure(error)):
                raise
            failure=official_abs_history.transport_failure(requested,error)
            # Append the actual OAI transport failure before trying another
            # official representation; even a failed fallback cannot erase it.
            with store.connection() as conn:
                current=conn.execute('SELECT * FROM pipeline_queue WHERE id=%s FOR UPDATE',(task['id'],)).fetchone()
                if current['state'] not in CLAIMABLE:return {'state':current['state'],'unchanged':True}
                if current['cursor']!=original_cursor:return {'state':current['state'],'cursor_changed':True}
                conn.execute('''INSERT INTO pipeline_events(task_id,role,stage,state,details)
                  VALUES(%s,'historical','original_submission_oai_transport_failure','failed',%s)''',
                  (task['id'],Jsonb({'original_failure':failure,'prior_queue_error':current.get('error'),
                                    'prior_cursor':current['cursor'],'fallback_provider':'arxiv_official_abs_history'})))
            # acquisition.fetch owns the SAME arXiv lock/cooldown. In particular
            # provider_busy, 403/429 and shared cooldown are never cleared here.
            found=official_abs_history.fetch_record(requested,transport_fallback_from=failure)
    except Exception:
        # The generic pipeline retry handler must not overwrite a manual
        # pause/cancellation that arrived while this network request ran.
        current=store.one('SELECT state FROM pipeline_queue WHERE id=%s',(task['id'],))
        if current and current['state'] not in CLAIMABLE:return {'state':current['state'],'unchanged':True}
        raise
    with store.connection() as conn:
        live=conn.execute('SELECT * FROM pipeline_queue WHERE id=%s FOR UPDATE',(task['id'],)).fetchone()
        if live['state'] not in CLAIMABLE:return {'state':live['state'],'unchanged':True}
        if live['cursor']!=original_cursor:return {'state':live['state'],'cursor_changed':True}
        metadata=found['candidate'].get('metadata',{})
        returned=paper_dedup.normalize_arxiv(metadata.get('canonical_arxiv_id') or metadata.get('arxiv_id') or found['candidate'].get('url'))
        if returned!=requested:raise ValueError('Official GetRecord response does not identify the requested source ID')
        conn.execute("""INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role)
          VALUES(%s,'backfill','pipeline_managed','original_submission_verification',%s,%s,'pipeline_reference') ON CONFLICT DO NOTHING""",
          (task['id'],Jsonb({'provider':found['coverage'].get('provider','arxiv_oai'),'ids':ids}),Jsonb({'whole_task_item_limit':None})))
        history.enqueue(conn,'normalization','metadata_page','record-repair:'+task['id']+':'+ids[offset],
          {'job_id':task['id'],'candidates':[found['candidate']],'coverage':found['coverage'],
           'record_repair_task_id':task['id'],**{key:payload[key] for key in ('census_id','generation','reference_scope') if key in payload},
           'priority':'user_requested' if payload.get('force') else 'bulk_bootstrap'})
        strong=_strong(conn,ids);offset+=1
        while offset<len(ids) and ids[offset] in strong:offset+=1
        cursor['offset']=offset
        state='waiting_children' if offset==len(ids) else 'queued'
        _finish(conn,live,state,cursor,delay=15 if state=='waiting_children' else 0,
          details={'arxiv_id':requested,'raw_sha256':found['raw_sha256'],
                   'candidate_first_submission_status':metadata.get('first_submission_status'),
                   'actual_source_provider':found['coverage'].get('provider'),
                   'transport_fallback_from':found['coverage'].get('transport_fallback_from'),
                   'date_verification_waits_for_normalization':True})
    return {'state':state,'offset':offset,'requested_id':requested}
