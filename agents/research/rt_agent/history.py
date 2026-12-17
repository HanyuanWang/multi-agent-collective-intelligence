"""OAI bulk partitions and durable normalization handoff, not search-page samples."""
import calendar
import json
import os
import time
from datetime import date, datetime, timedelta, timezone

from psycopg.types.json import Jsonb
from . import monitor_store as ms, store

CORE=['cs.AI','cs.LG','cs.CL','cs.CV','cs.RO','cs.MA','cs.IR','stat.ML']
CROSS=['cs.DC','cs.PF','cs.CR','cs.NE','cs.HC']
SCIENCE=['cond-mat.mtrl-sci','cond-mat.soft','physics.chem-ph','physics.bio-ph',
         'physics.comp-ph','physics.data-an','q-bio.BM','q-bio.QM','q-bio.NC']
START='2024-11-03'
END='2026-11-02'


def event(task_id,role,stage,state,details):
    store.one('INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,%s,%s,%s,%s) RETURNING id',
              (task_id,role,stage,state,Jsonb(details)))


def enqueue(conn,role,kind,key,payload):
    return conn.execute('''INSERT INTO pipeline_queue(id,role,kind,identity_key,payload)
        VALUES(%s,%s,%s,%s,%s) ON CONFLICT(identity_key) DO UPDATE SET identity_key=excluded.identity_key RETURNING id''',
        (store.identifier(),role,kind,key,Jsonb(payload))).fetchone()['id']


def month_ranges(start,end):
    current=date.fromisoformat(str(start)[:10]);last=date.fromisoformat(str(end)[:10])
    while current<=last:
        until=min(last,current.replace(day=calendar.monthrange(current.year,current.month)[1]))
        yield current,until
        current=until+timedelta(days=1)


def plan(start=START,end=END,cutoff=None):
    from . import oai
    existing=store.one('SELECT * FROM historical_campaigns WHERE target_start=%s AND target_end=%s ORDER BY created_at DESC LIMIT 1',(start,end))
    if existing and cutoff is None:
        return {'campaign_id':existing['id'],'partitions':store.one("SELECT count(*) AS n FROM historical_partitions WHERE campaign_id=%s AND partition_kind='historical' AND metadata_prefix=%s AND end_datestamp>=%s",(existing['id'],existing['config'].get('preferred_metadata_prefix','arXiv'),existing['target_start']))['n'],
                'existing_plan_preserved':True,'harvest_cutoff':str(existing['harvest_cutoff']),'missing_sets':existing['config'].get('missing_sets',[])}
    cutoff=cutoff or date.today().isoformat()
    identification=oai.identify();formats=oai.list_formats();sets=[];cursor={};set_proof=[]
    while True:
        page=oai.list_sets(cursor);sets+=page['items'];set_proof.append({k:v for k,v in page.items() if k!='items'})
        if page['exhausted']:
            break
        cursor=page['cursor']
    advertised={item['prefix'] for item in formats['items']}
    if 'arXivRaw' not in advertised:
        raise RuntimeError('Original-version arXivRaw format not advertised; no fake plan created')
    mapping=oai.resolve_category_sets(sets,CORE+CROSS+SCIENCE)
    earliest=identification['earliest_datestamp'][:10]
    config={'core':CORE,'cross':CROSS,'science':SCIENCE,'metadata_prefix':'arXivRaw','preferred_metadata_prefix':'arXivRaw',
            'include_robotics':True,'taxonomy_version':'technology-taxonomy-20261103.1',
            'date_semantics':'Harvest target-start OAI datestamp through frozen cutoff, filter original v1 date; incremental overlap catches later updates. OAI created alone is unverified.',
            'missing_sets':mapping['missing'],'oai_source_total_may_be_unavailable':True,
            'independent_audit_required':True,'whole_task_item_limit':None}
    discovery={'identify':identification,'formats':formats,'sets':sets,'set_proof':set_proof}
    identity=ms.digest([start,end,cutoff,config])
    with store.connection() as conn:
        campaign=conn.execute('''INSERT INTO historical_campaigns(id,identity_key,target_start,target_end,harvest_cutoff,
            earliest_datestamp,config,discovery) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT(identity_key) DO UPDATE SET identity_key=excluded.identity_key RETURNING *''',
            (store.identifier(),identity,start,end,cutoff,earliest,Jsonb(config),Jsonb(discovery))).fetchone()
        count=0
        for category,set_spec in mapping['mapping'].items():
            scope_type='core' if category in CORE else 'cross' if category in CROSS else 'science'
            for first,last in month_ranges(max(earliest,start),cutoff):
                key=ms.digest([campaign['id'],set_spec,str(first),str(last),'arXivRaw'])
                conn.execute('''INSERT INTO historical_partitions(id,campaign_id,identity_key,category,scope_type,
                    set_spec,metadata_prefix,start_datestamp,end_datestamp) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT(identity_key) DO NOTHING''',
                    (store.identifier(),campaign['id'],key,category,scope_type,set_spec,'arXivRaw',first,last))
                count+=1
            inc_id=ms.digest([campaign['id'],set_spec,'incremental','arXivRaw'])[:32]
            conn.execute('''INSERT INTO incremental_harvests(id,campaign_id,category,scope_type,set_spec,metadata_prefix,next_due_at)
                VALUES(%s,%s,%s,%s,%s,'arXivRaw',now()) ON CONFLICT DO NOTHING''',
                (inc_id,campaign['id'],category,scope_type,set_spec))
        # The daily limit replenishes automatically; it is not a total-study cap.
        conn.execute("INSERT INTO budget_windows(role,daily_limit) VALUES('fulltext',100) ON CONFLICT DO NOTHING")
    event(campaign['id'],'historical','plan','queued',{'partitions':count,'target_start':start,'target_end':end,
          'harvest_from':max(earliest,start),'source_earliest_datestamp':earliest,'harvest_through':cutoff,'missing_sets':mapping['missing']})
    seed_audits(campaign['id'])
    from .submission_census import seed
    seed(campaign['id'])
    return {'campaign_id':campaign['id'],'partitions':count,'verified_sets':mapping['mapping'],'missing_sets':mapping['missing']}


def schedule_incremental():
    with store.connection() as conn:
        rows=conn.execute('''SELECT i.*,c.harvest_cutoff FROM incremental_harvests i JOIN historical_campaigns c ON c.id=i.campaign_id
             WHERE i.active_partition_id IS NULL AND i.next_due_at<=now()
              AND i.metadata_prefix=COALESCE(c.config->>'preferred_metadata_prefix',i.metadata_prefix)
             FOR UPDATE OF i SKIP LOCKED LIMIT 4''').fetchall()
        for row in rows:
            lower=(row['last_response_date'].date()-timedelta(days=1)) if row['last_response_date'] else row['harvest_cutoff']
            pid=store.identifier();key=ms.digest([row['id'],str(lower),store.timestamp()])
            conn.execute('''INSERT INTO historical_partitions(id,campaign_id,identity_key,category,scope_type,set_spec,
                metadata_prefix,start_datestamp,end_datestamp,partition_kind) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,NULL,'incremental')''',
                (pid,row['campaign_id'],key,row['category'],row['scope_type'],row['set_spec'],row['metadata_prefix'],lower))
            conn.execute('UPDATE incremental_harvests SET active_partition_id=%s WHERE id=%s',(pid,row['id']))


def claim_partition(kind,owner):
    with store.connection() as conn:
        row=conn.execute('''SELECT p.*,c.target_start,c.target_end,c.harvest_cutoff FROM historical_partitions p
            JOIN historical_campaigns c ON c.id=p.campaign_id
            WHERE partition_kind=%s AND state IN ('queued','retry_wait','budget_wait') AND next_run_at<=now()
              AND (partition_kind='incremental' OR end_datestamp>=c.target_start)
              AND metadata_prefix=COALESCE(c.config->>'preferred_metadata_prefix',metadata_prefix)
              AND (partition_kind='incremental' OR c.config->>'bulk_bootstrap_asset' IS NULL
                OR EXISTS(SELECT 1 FROM snapshot_oai_tails t WHERE t.partition_id=p.id
                  AND t.snapshot_id=c.config->>'bulk_bootstrap_asset'))
            ORDER BY CASE WHEN EXISTS(SELECT 1 FROM snapshot_oai_tails t WHERE t.partition_id=p.id) THEN 0 ELSE 1 END,
            CASE scope_type WHEN 'core' THEN 0 WHEN 'cross' THEN 1 ELSE 2 END,
            next_run_at,start_datestamp,CASE category WHEN 'cs.MA' THEN 0 ELSE 1 END,created_at
            FOR UPDATE OF p SKIP LOCKED LIMIT 1''',(kind,)).fetchone()
        if row:
            scope={'provider':'arxiv_oai','partition_id':row['id'],'category':row['category'],'set_spec':row['set_spec'],
                   'target_start':str(row['target_start']),'target_end':str(row['target_end']),
                   'start_datestamp':str(row['start_datestamp']),'end_datestamp':str(row['end_datestamp']) if row['end_datestamp'] else None}
            conn.execute('''INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role)
                VALUES(%s,'backfill','pipeline_managed','oai_harvest',%s,%s,%s) ON CONFLICT(id) DO NOTHING''',
                (row['id'],Jsonb(scope),Jsonb({'whole_task_item_limit':None,'page_budget_only':True}),kind))
            conn.execute("UPDATE historical_partitions SET state='running',claimed_by=%s,heartbeat=now() WHERE id=%s",(owner,row['id']))
        return row


def commit_page(partition,found,request_cursor):
    """Raw asset + cursor + downstream task commit together; replay is idempotent."""
    key=ms.digest([request_cursor,found['raw_sha256']])
    coverage=found.get('coverage',{})
    candidates=found.get('candidates',[])
    unparsed=found.get('unparsed_records',[])
    deleted=found.get('deleted_records',[])
    unmatched=found.get('unmatched',[])
    response_date=coverage.get('response_date') or coverage.get('oai_response_date')
    source_total=coverage.get('source_total')
    raw_count=coverage.get('raw_record_count') or coverage.get('records_in_page') or len(candidates)+len(unmatched)+len(unparsed)+len(deleted)
    with store.connection() as conn:
        # Also correct dates of already indexed records which Raw-v1 proves are
        # outside the target window. Retain all previous metadata versions.
        corrections=[item['candidate'] for item in unmatched if item.get('candidate')]
        if corrections:
            keyed={ms.identity(item)[0]:item for item in corrections}
            present={r['candidate_key'] for r in conn.execute('SELECT candidate_key FROM research_candidates WHERE candidate_key=ANY(%s)',(list(keyed),)).fetchall()}
            corrections=[keyed[key] for key in present]
        old=conn.execute('SELECT id FROM harvest_pages WHERE partition_id=%s AND page_key=%s',(partition['id'],key)).fetchone()
        if not old:
            page_id=store.identifier()
            conn.execute('''INSERT INTO harvest_pages(id,partition_id,page_key,request_cursor,next_cursor,exhausted,
                raw_sha256,raw_path,source_url,response_date,record_count,matching_count,unparsed,deleted,coverage)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                (page_id,partition['id'],key,Jsonb(request_cursor),Jsonb(found['cursor']),found['exhausted'],
                 found['raw_sha256'],found['raw_path'],found['source_url'],response_date,raw_count,len(candidates),
                 Jsonb(unparsed),Jsonb(deleted),Jsonb(coverage)))
            if candidates or corrections:
                is_tail=bool(conn.execute('SELECT 1 FROM snapshot_oai_tails WHERE partition_id=%s',(partition['id'],)).fetchone())
                enqueue(conn,'normalization','metadata_page','normalize:'+page_id,
                        {'page_id':page_id,'partition_id':partition['id'],'campaign_id':partition['campaign_id'],
                         'candidates':candidates+corrections,'coverage':coverage,'source_url':found['source_url'],
                         **({'priority':'bulk_bootstrap'} if is_tail else {})})
            for record in deleted:
                enqueue(conn,'linking','oai_deleted','deleted:'+ms.digest(record),{'record':record,'page_id':page_id})
            if unparsed:
                enqueue(conn,'normalization','parse_quarantine','quarantine:'+page_id,
                        {'page_id':page_id,'records':unparsed,'source_url':found['source_url']})
            conn.execute('''UPDATE historical_partitions SET pages=pages+1,records_seen=records_seen+%s,
                 target_records=target_records+%s,unmatched_records=unmatched_records+%s,parse_failures=parse_failures+%s,
                 deleted_records=deleted_records+%s WHERE id=%s''',
                 (raw_count,len(candidates),len(unmatched),len(unparsed),len(deleted),partition['id']))
        else:
            page_id=old['id']
        terminal=bool(found['exhausted'])
        state='completed_with_gaps' if terminal and (unparsed or partition['parse_failures']) else 'completed' if terminal else 'queued'
        conn.execute('''UPDATE historical_partitions SET cursor=%s,state=%s,claimed_by=NULL,heartbeat=now(),error=NULL,
             next_run_at=now(),source_total=CASE WHEN %s THEN NULL ELSE COALESCE(%s,source_total) END,
             denominator_basis=CASE WHEN %s THEN 'inconsistent_upstream_total' WHEN %s::bigint IS NULL THEN denominator_basis ELSE 'provided_by_upstream_OAI' END,
             first_response_date=COALESCE(first_response_date,%s::timestamptz),last_response_date=%s,
             pagination_complete=%s,completed_at=CASE WHEN %s THEN now() ELSE NULL END WHERE id=%s''',
             (Jsonb(found['cursor']),state,bool(coverage.get('source_total_inconsistent')),source_total,
              bool(coverage.get('source_total_inconsistent')),source_total,response_date,response_date,terminal,terminal,partition['id']))
        if terminal and partition['partition_kind']=='incremental':
            # Date granularity + one-day overlap; use source ListRecords response,
            # never Identify's potentially cached administration timestamp.
            conn.execute('''UPDATE incremental_harvests SET active_partition_id=NULL,last_response_date=%s,
               last_success_at=now(),next_due_at=now()+(interval_seconds*interval '1 second') WHERE active_partition_id=%s''',
               (response_date,partition['id']))
    event(partition['id'],'historical' if partition['partition_kind']=='historical' else 'incremental',
          'page_persisted',state,{'page_id':page_id,'records':raw_count,'matched_target':len(candidates),
          'next_cursor':found['cursor'],'source_total':source_total,'pagination_complete':terminal,
          'coverage_complete_claimed':False})
    return page_id


def harvest(partition):
    from . import oai
    role='historical' if partition['partition_kind']=='historical' else 'incremental'
    scope={'set_spec':partition['set_spec'],'metadata_prefix':partition['metadata_prefix'],
           'start_datestamp':str(partition['start_datestamp']),
           'end_datestamp':str(partition['end_datestamp']) if partition['end_datestamp'] else None,
           'target_start':str(partition['target_start']),
           'target_end':str(partition['target_end']) if role=='historical' else None}
    try:
        found=oai.fetch_page(scope,partition['cursor'])
        return commit_page(partition,found,partition['cursor'])
    except Exception as exc:
        code=getattr(exc,'code',type(exc).__name__)
        source_wait=(code=='provider_busy' or (code=='rate_limited' and getattr(exc,'request_started',None) is False))
        retry=partition['retry_count']+(0 if source_wait else 1)
        error={'code':code,'message':str(exc)[:600],'attempt':retry,'scope':scope}
        if code=='badResumptionToken':
            # Expired token is never fabricated. Replay only this durable month;
            # pages/works already stored remain deduplicated and auditable.
            store.one("""UPDATE historical_partitions SET cursor='{}',state='queued',token_restarts=token_restarts+1,
                       error=%s,claimed_by=NULL,next_run_at=now()+interval '15 seconds' WHERE id=%s RETURNING id""",
                      (Jsonb(error),partition['id']))
        else:
            delay=max(15 if source_wait else min(21600,30*2**min(retry,9)),int(getattr(exc,'retry_after',0) or 0))
            from .provider_wait import provider_wait_delay
            delay=provider_wait_delay(exc,delay)
            store.one("""UPDATE historical_partitions SET state='retry_wait',retry_count=%s,error=%s,claimed_by=NULL,
                       next_run_at=now()+(%s*interval '1 second') WHERE id=%s RETURNING id""",
                      (retry,Jsonb(error),delay,partition['id']))
        event(partition['id'],role,'fetch_failed','retry_wait',error)


def recover(role):
    # Called only while holding this role's database advisory lock.
    if role in ('historical','incremental'):
        kind=role if role=='incremental' else 'historical'
        store.one("UPDATE historical_partitions SET state='queued',claimed_by=NULL WHERE state='running' AND partition_kind=%s RETURNING id",(kind,))
    store.one("UPDATE pipeline_queue SET state='queued',claimed_by=NULL WHERE role=%s AND state='running' RETURNING id",(role,))


def claim_pipeline(role,owner,kinds=None,exclude_kinds=None):
    with store.connection() as conn:
        row=conn.execute('''SELECT * FROM pipeline_queue WHERE role=%s AND state IN ('queued','retry_wait','budget_wait','waiting_children')
                   AND next_run_at<=now() AND (%s::text[] IS NULL OR kind=ANY(%s::text[]))
                   AND (%s::text[] IS NULL OR kind<>ALL(%s::text[]))
                   ORDER BY CASE WHEN payload->>'force'='true' THEN 0
                    WHEN payload->>'priority' IN ('user_requested','bulk_bootstrap') THEN 1 ELSE 2 END,
                    next_run_at,created_at FOR UPDATE SKIP LOCKED LIMIT 1''',(role,kinds,kinds,exclude_kinds,exclude_kinds)).fetchone()
        if row:
            conn.execute("UPDATE pipeline_queue SET state='running',claimed_by=%s,heartbeat=now() WHERE id=%s",(owner,row['id']))
        return row


def task_update(task,state,cursor=None,error=None,delay=0):
    store.one('''UPDATE pipeline_queue SET state=%s,cursor=COALESCE(%s,cursor),error=%s,claimed_by=NULL,
          next_run_at=now()+(%s*interval '1 second'),completed_at=CASE WHEN %s='completed' THEN now() ELSE NULL END
          WHERE id=%s RETURNING id''',(state,Jsonb(cursor) if cursor is not None else None,Jsonb(error) if error else None,delay,state,task['id']))


def import_extensions():
    config=json.loads((store.ROOT/'config/sources_extensions.json').read_text('utf-8-sig'))
    with store.connection() as conn:
        for source in config['sources']:
            states=dict(source['states'],registered=True)
            conn.execute('''INSERT INTO source_capabilities(id,config,states,history_coverage) VALUES(%s,%s,%s,%s)
                ON CONFLICT(id) DO UPDATE SET config=excluded.config,updated_at=now()''',
                (source['source_id'],Jsonb(dict(source,provenance=config['provenance'])),Jsonb(states),Jsonb(source.get('history_coverage',{}))))
    return len(config['sources'])


def seed_audits(campaign_id):
    """Independent, predeclared time strata; not chosen from successful samples."""
    with store.connection() as conn:
        categories=[row['category'] for row in conn.execute('SELECT DISTINCT category FROM historical_partitions WHERE campaign_id=%s',(campaign_id,)).fetchall()] or CORE
        for category in categories:
            for day in ('2024-11-03','2025-11-03','2026-11-02'):
                audit=conn.execute('''INSERT INTO coverage_audits(id,campaign_id,category,sample_start,sample_end)
                    VALUES(%s,%s,%s,%s,%s) ON CONFLICT(campaign_id,category,sample_start,sample_end)
                    DO UPDATE SET campaign_id=excluded.campaign_id RETURNING id''',
                    (store.identifier(),campaign_id,category,day,day)).fetchone()['id']
                enqueue(conn,'linking','coverage_audit','audit:'+audit,{'audit_id':audit})
    return len(categories)*3


def seed_identity_sweep():
    with store.connection() as conn:
        return enqueue(conn,'linking','paper_identity_sweep','paper-identities:recurring-v1',
                       {'interval_seconds':21600,'boundary':'Exact shared identifiers only; unidentified cross-source duplicates remain uncertain'})


def audit(task):
    from .arxiv_monitor import discover,DATE_SCOPE_POLICY
    row=store.one('SELECT * FROM coverage_audits WHERE id=%s',(task['payload']['audit_id'],))
    old_evidence=list(row['source_evidence'])
    last_generation=int(old_evidence[-1].get('reference_generation',1)) if old_evidence else 0
    requested=task['payload'].get('reference_generation',0)
    if type(requested) is not int or requested<0:raise ValueError('Audit reference_generation must be a nonnegative integer')
    policy_current=not old_evidence or old_evidence[-1].get('coverage',{}).get('calendar_date_policy')==DATE_SCOPE_POLICY
    same_policy=policy_current and requested<=last_generation and row['state']!='reference_refresh_needed'
    reference_generation=max(1,last_generation) if same_policy else max(1,last_generation+1,requested)
    found=discover({'provider':'arxiv_api','categories':[row['category']],
        'start_date':str(row['sample_start']),'end_date':str(row['sample_end'])},task['cursor'] if same_policy else {},limit=100)
    identifiers={item['metadata']['canonical_arxiv_id'] for item in found['candidates']}
    total=found['coverage'].get('total_reported')
    old_totals={e['coverage'].get('total_reported') for e in old_evidence
        if int(e.get('reference_generation',1))==last_generation and type(e.get('coverage',{}).get('total_reported')) is int}
    changed=bool(same_policy and type(total) is int and old_totals and old_totals!={total})
    if changed and int(task['cursor'].get('start',0))!=0:
        # Preserve the actual changed page; it cannot replace missing page0.
        evidence=old_evidence+[{'coverage':found['coverage'],'source_ids':sorted(identifiers),
            'fetched_at':store.timestamp(),'reference_generation':reference_generation,
            'source_total_changed_mid_pagination':True}]
        error={'code':'audit_source_total_changed','previous_source_totals':sorted(old_totals),
            'new_source_total':total,'next_reference_generation':last_generation+1}
        with store.connection() as conn:
            conn.execute('''UPDATE coverage_audits SET state='reference_refresh_needed',source_total=NULL,
                source_ids='[]',missing_ids='[]',cursor='{}',source_evidence=%s,error=%s,checked_at=now() WHERE id=%s''',
                (Jsonb(evidence),Jsonb(error),row['id']))
            conn.execute("UPDATE pipeline_queue SET state='queued',cursor='{}',error=%s,claimed_by=NULL,next_run_at=now(),completed_at=NULL WHERE id=%s",(Jsonb(error),task['id']))
        event(task['id'],'linking','coverage_audit_source_changed','reference_refresh_needed',error)
        return
    if changed:
        # A genuine source page0 can start the next generation immediately.
        reference_generation=last_generation+1;same_policy=False
    prior=set(row['source_ids']) if same_policy else set();prior.update(identifiers)
    keys=['arxiv:'+value for value in sorted(prior)]
    existing={r['candidate_key'][6:] for r in store.rows("SELECT candidate_key FROM research_candidates WHERE candidate_key=ANY(%s)",(keys,))} if keys else set()
    missing=sorted(prior-existing)
    evidence=old_evidence+[{'coverage':found['coverage'],'source_ids':sorted(identifiers),'fetched_at':store.timestamp(),
      'reference_generation':reference_generation,'previous_reference_retained':not same_policy}]
    total=found['coverage'].get('total_reported')
    current_evidence=[e for e in evidence if e.get('reference_generation')==reference_generation]
    reference_complete=found['exhausted'] and isinstance(total,int) and not isinstance(total,bool) and len(prior)==total and all(
      not e['coverage'].get('unparsed_entries') and e['coverage'].get('total_reported')==total
      and e['coverage'].get('calendar_date_policy')==DATE_SCOPE_POLICY for e in current_evidence)
    state=('gaps_found' if missing else 'verified') if reference_complete else 'unverifiable_reference' if found['exhausted'] else 'partial'
    with store.connection() as conn:
        conn.execute('''UPDATE coverage_audits SET state=%s,source_total=%s,source_ids=%s,missing_ids=%s,cursor=%s,
              source_evidence=%s,checked_at=now(),error=NULL WHERE id=%s''',
              (state,found['coverage'].get('total_reported'),Jsonb(sorted(prior)),Jsonb(missing),Jsonb(found['cursor']),Jsonb(evidence),row['id']))
    # Audits don't insert their expected reference papers into the index before
    # comparing. A failed sample remains a real, reproducible gap.
    task_update(task,'completed' if reference_complete and not missing else 'retry_wait' if found['exhausted'] else 'queued',
                {} if found['exhausted'] else found['cursor'],delay=3600 if found['exhausted'] and (missing or not reference_complete) else 0)
    event(task['id'],'linking','coverage_audit',state,{'audit_id':row['id'],'source_total':found['coverage'].get('total_reported'),
        'missing_ids':missing,'not_whole_two_year_denominator':True})
