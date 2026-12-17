"""Six durable logical worker roles sharing upstream limits and one database."""
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from psycopg.types.json import Jsonb
from . import acquisition, extraction, history, monitor_store as ms, normalization, store, worker

ROLES=['historical','normalization','fulltext','github','linking','incremental']
LOG=logging.getLogger(__name__)


def reserve_budget(role,ticket=None):
    with store.connection() as conn:
        row=conn.execute('SELECT *,CURRENT_DATE AS today FROM budget_windows WHERE role=%s FOR UPDATE',(role,)).fetchone()
        if not row:
            return True,0
        if row['window_start']!=row['today']:
            conn.execute("UPDATE budget_windows SET window_start=CURRENT_DATE,used=0,next_reset_at=date_trunc('day',now())+interval '1 day' WHERE role=%s",(role,))
            row['used']=0
        if row['used']>=row['daily_limit']:
            return False,max(1,int((row['next_reset_at']-datetime.now(timezone.utc)).total_seconds()))
        conn.execute('UPDATE budget_windows SET used=used+1 WHERE role=%s',(role,))
        if ticket is not None:ticket.update(role=role,window_start=row['today'])
    return True,0


def fulltext(task):
    payload=task['payload'];cursor=dict(task['cursor']);cid=payload['candidate_id']
    candidate=store.one('SELECT * FROM research_candidates WHERE id=%s',(cid,))
    selected=store.one('SELECT * FROM candidate_versions WHERE id=%s',(payload['metadata_version_id'],))
    if selected:
        candidate['metadata']=selected['metadata']
    from . import fulltext_runtime
    date_scope=store.one('SELECT first_submitted_at,submission_date_status FROM paper_index_state WHERE candidate_id=%s',(cid,))
    if (task['kind']=='acquire_candidate' and not payload.get('force') and payload.get('priority')!='user_requested'
        and date_scope and date_scope['submission_date_status'] in ('verified_v1_history','verified_submission_history','verified_snapshot_v1_history')
        and date_scope['first_submitted_at'] and str(date_scope['first_submitted_at'])<history.START):
        history.task_update(task,'completed_with_gaps',{'network_requests':0,'source_record_retained':True},
          {'code':'automatic_l2_date_scope_corrected','verified_first_submission':str(date_scope['first_submitted_at'])})
        return
    cached=fulltext_runtime.cached_content(candidate,candidate['metadata'])
    if cached:
        with store.connection() as conn:
            conn.execute('UPDATE research_candidates SET artifact_id=%s,status=%s WHERE id=%s',
                         (cached['artifact_id'],'fulltext_acquired',cid))
            conn.execute("UPDATE paper_index_state SET layer='L2_content_acquired' WHERE candidate_id=%s",(cid,))
            if cached.get('deep_analysis_complete')!='true':
                from .technical_analysis import enqueue
                enqueue(conn,cached['artifact_id'],cached['version_id'])
        history.task_update(task,'completed',{'artifact_id':cached['artifact_id'],'version_id':cached['version_id'],
          'reused_same_content_version':True,'network_requests':0,'metadata_version_id':payload['metadata_version_id']})
        from .fulltext_equivalence import release_completed
        release_completed(task,cached['artifact_id'],cached['version_id'])
        history.event(task['id'],'fulltext','existing_content_verified','completed',
          {'artifact_id':cached['artifact_id'],'version_id':cached['version_id'],'network_requests':0,'deep_analysis_complete':False})
        return
    requested_url=candidate['canonical_url']
    identifier=candidate['metadata'].get('arxiv_id')
    if identifier and acquisition._arxiv_id('https://arxiv.org/abs/'+identifier):
        requested_url='https://arxiv.org/abs/'+identifier
    scope={'provider':'arxiv' if candidate['kind']=='paper' else 'github','url':requested_url,
           'candidate_id':cid,'include_robotics':True,'metadata_version_id':payload['metadata_version_id']}
    store.one('''INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role)
        VALUES(%s,'backfill','pipeline_managed','fulltext',%s,%s,'fulltext') ON CONFLICT(id) DO NOTHING RETURNING id''',
        (task['id'],Jsonb(scope),Jsonb({'daily_budget':True,'whole_task_item_limit':None})))
    if not cursor.get('document'):
        ticket={};allowed,delay=reserve_budget('fulltext',ticket)
        if not allowed:
            history.task_update(task,'budget_wait',error={'code':'daily_budget_wait','message':'Await daily attempts budget; not completed'},delay=delay)
            return
        task['_fulltext_budget_ticket']=ticket
        if candidate['kind']=='paper' and not acquisition._arxiv_id(candidate['canonical_url']) and candidate['metadata'].get('pdf_url'):
            pdf_url=candidate['metadata']['pdf_url'];response=acquisition.fetch(pdf_url,24_000_000)
            parsed_pdf=acquisition.parse_pdf(response['body'],response['url'])
            doc={'artifact_key':candidate['candidate_key'],'kind':'paper','title':candidate['title'],
                 'source_url':candidate['canonical_url'],'version':'sha256:'+response['raw_sha256'],
                 'metadata':candidate['metadata'],'sections':parsed_pdf['sections'],'links':parsed_pdf['links'],
                 'coverage':parsed_pdf['coverage'],'raw_sha256':response['raw_sha256'],'raw_path':response['raw_path'],
                 'fetched_at':response['fetched_at'],'content_status':'parse_incomplete' if parsed_pdf['coverage'].get('empty_or_unreadable_pages') else 'fulltext_acquired',
                 'assets':[{'kind':'pdf','url':pdf_url}],'gaps':['Official PDF acquired; visual table/figure and deep semantic analysis not yet complete'],
                 'extractor_version':acquisition.EXTRACTOR_VERSION}
        elif candidate['kind']=='paper' and not acquisition._arxiv_id(requested_url):
            raise acquisition.AcquisitionError('No lawful fulltext URL in the selected metadata; L1 retained for source recheck',code='fulltext_url_unavailable',retry_after=86400)
        else:
            doc=acquisition.acquire({'url':requested_url,'kind':candidate['kind'],
                                     'title':candidate['title'],'metadata':candidate['metadata']})
        cursor['document']=doc
        store.one('UPDATE pipeline_queue SET cursor=%s,heartbeat=now() WHERE id=%s RETURNING id',(Jsonb(cursor),task['id']))
    doc=cursor['document'];parsed=extraction.extract(doc)
    result=store.ingest(doc,parsed,task['id'])
    with store.connection() as conn:
        conn.execute('UPDATE research_candidates SET artifact_id=%s,status=%s WHERE id=%s',(result['artifact_id'],doc['content_status'],cid))
        conn.execute("UPDATE paper_index_state SET layer=%s WHERE candidate_id=%s",('L2_content_acquired' if doc['content_status']=='fulltext_acquired' else 'L1',cid))
        history.enqueue(conn,'linking','link_artifact','link:'+result['version_id'],dict(result,job_id=task['id']))
        if candidate['kind']=='paper' and doc['content_status']=='fulltext_acquired':
            from .technical_analysis import enqueue
            enqueue(conn,result['artifact_id'],result['version_id'])
    state='completed_with_gaps' if doc['content_status']!='fulltext_acquired' else 'completed'
    if doc['content_status']=='metadata_only':
        state='retry_wait'
        cursor.pop('document',None)
        history.task_update(task,'retry_wait',cursor,{'code':'fulltext_unavailable','message':'Metadata retained, not fulltext analysis success'},86400)
    else:
        history.task_update(task,state,{'artifact_id':result['artifact_id'],'version_id':result['version_id']})
        if state=='completed':
            from .fulltext_equivalence import release_completed
            release_completed(task,result['artifact_id'],result['version_id'])
    store.one('UPDATE research_jobs SET status=%s,stage=%s,last_success_at=now() WHERE id=%s RETURNING id',
              (state,'extractive_partial_not_deep_analysis',task['id']))
    history.event(task['id'],'fulltext','content_persisted',state,dict(result,content_status=doc['content_status'],
                          analysis_status=parsed['analysis_status'],deep_analysis_complete=False))


def link(task):
    if task['kind']=='paper_identity_sweep' and ((task.get('error') or {}).get('code')=='identity_legacy_scan_resource_wait' or (task.get('identity_key')=='paper-identities:recurring-v1' and not task['payload'].get('bounded_execution_ready'))):
        history.task_update(task,'budget_wait',task['cursor'],{'code':'identity_legacy_scan_resource_wait','message':'Await bounded identity executor; source records retained'},delay=21600)
        return
    if task['kind']=='paper_identity_sweep':
        from .paper_dedup import resolve_papers
        result=resolve_papers()
        history.task_update(task,'queued',{'last_success_at':store.timestamp(),'stats':result},delay=task['payload']['interval_seconds'])
        history.event(task['id'],'linking','paper_identities_resolved','completed',result)
        return
    if task['kind']=='coverage_audit':
        return history.audit(task)
    if task['kind']=='oai_deleted':
        record=task['payload']['record']
        history.event(task['id'],'linking','oai_metadata_deleted','recorded',
                      {'record':record,'not_scientific_retraction':True})
        history.task_update(task,'completed')
        return
    payload=task['payload']
    version=store.one('SELECT * FROM artifact_versions WHERE id=%s',(payload['version_id'],))
    if not version:
        raise ValueError('Original artifact version missing; cannot link fabricated content')
    ms.connect_artifact(version['document'],{'artifact_id':version['artifact_id'],'version_id':version['id']},store.job(payload['job_id']))
    history.task_update(task,'completed')


def process(task):
    try:
        if task['kind']=='technical_analysis':
            from .technical_analysis import process as analysis_process
            analysis_process(task)
        elif task['kind']=='coverage_acceptance':
            from .acceptance import process as acceptance_process
            acceptance_process(task)
        elif task['kind'] in ('official_inventory','official_inventory_fetch','official_inventory_associate'):
            from .official_inventory import process as inventory_process
            inventory_process(task)
        elif task['kind'] in ('bulk_snapshot_download','bulk_snapshot_scan'):
            from .bulk_snapshot import process as bulk_process
            bulk_process(task)
        elif task['kind']=='snapshot_existing_date_repair':
            from .snapshot_existing_date_repair import process as existing_date_process
            existing_date_process(task)
        elif task['kind']=='fulltext_html_parse_upgrade':
            from .fulltext_reparse import process as reparse_process
            reparse_process(task)
        elif task['kind']=='fulltext_equivalence_maintenance':
            from .fulltext_equivalence import process as equivalence_process
            equivalence_process(task)
        elif task['kind']=='bulk_metadata_page':
            from .bulk_l1 import process as bulk_l1_process
            bulk_l1_process(task)
        elif task['kind']=='bulk_taxonomy_page':
            from .bulk_l1 import process_taxonomy
            process_taxonomy(task)
        elif task['kind'] in ('acl_manifest_expand','acl_manifest_event'):
            from .public_sources import process as public_process
            public_process(task)
        elif task['kind']=='independent_census':
            from .submission_census import process as census_process
            census_process(task)
        elif task['kind']=='census_gap_repair':
            from .submission_census import process_repair
            process_repair(task)
        elif task['kind']=='arxiv_record_repair':
            from .record_repair import process as record_process
            record_process(task)
        elif task['role']=='historical' and task['kind']=='proceedings_page':
            from . import proceedings
            payload=task['payload'];found=proceedings.discover(payload['scope'],task['cursor'],limit=1000)
            with store.connection() as conn:
                conn.execute('''INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role)
                   VALUES(%s,'backfill','pipeline_managed','proceedings_metadata',%s,%s,'pipeline_reference') ON CONFLICT DO NOTHING''',
                   (task['id'],Jsonb(payload['scope']),Jsonb({'whole_task_item_limit':None})))
                conn.execute('''INSERT INTO proceedings_harvests(id,provider,scope) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING''',
                             (task['id'],payload['scope']['provider'],Jsonb(payload['scope'])))
                page_id=ms.digest([task['id'],task['cursor']])
                inserted=conn.execute('''INSERT INTO proceedings_pages(id,harvest_id,request_cursor,next_cursor,candidates,unmatched,unparsed,coverage,unmatched_records,unparsed_records)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id''',
                    (page_id,task['id'],Jsonb(task['cursor']),Jsonb(found['cursor']),len(found['candidates']),
                     len(found.get('unmatched',[])),len(found.get('unparsed_records',[])),Jsonb(found['coverage']),
                     Jsonb(found.get('unmatched',[])),Jsonb(found.get('unparsed_records',[])))).fetchone()
                if inserted and found['candidates']:
                    history.enqueue(conn,'normalization','metadata_page','proceedings:'+task['id']+':'+ms.digest(task['cursor']),
                      {'job_id':task['id'],'candidates':found['candidates'],'coverage':found.get('coverage',{})})
                if inserted and found.get('unparsed_records'):
                    history.enqueue(conn,'normalization','parse_quarantine','proceedings-unparsed:'+page_id,
                                    {'records':found['unparsed_records'],'page_id':page_id})
                if inserted:
                    conn.execute('''UPDATE proceedings_harvests SET pages=pages+1,records_seen=records_seen+%s,coverage=%s,
                           state=CASE WHEN %s AND EXISTS(SELECT 1 FROM proceedings_pages p WHERE p.harvest_id=%s AND p.unparsed>0)
                            THEN 'completed_with_gaps' WHEN %s THEN 'completed' ELSE 'queued' END,last_synced_at=now() WHERE id=%s''',
                        (len(found['candidates']),Jsonb(found['coverage']),found['exhausted'],task['id'],found['exhausted'],task['id']))
                # Commit the handoff and checkpoint together, so a host interruption cannot inflate page counts.
                conn.execute('''UPDATE pipeline_queue SET state=%s,cursor=%s,error=NULL,claimed_by=NULL,
                    next_run_at=now(),completed_at=CASE WHEN %s THEN now() ELSE NULL END WHERE id=%s''',
                    ('completed' if found['exhausted'] else 'queued',Jsonb(found['cursor']),found['exhausted'],task['id']))
                source_id={'pmlr':'extension:pmlr','acl_anthology':'extension:acl-anthology'}[payload['scope']['provider']]
                conn.execute('''UPDATE source_capabilities SET states=states||%s,last_success_at=now(),updated_at=now(),
                    history_coverage=%s WHERE id=%s''',
                    (Jsonb({'metadata_searchable':True,'historically_backfillable':True}),Jsonb(found['coverage']),source_id))
            history.event(task['id'],'historical','proceedings_page','completed' if found['exhausted'] else 'queued',
                          {'metadata_records':len(found['candidates']),'coverage':found['coverage']})
        elif task['role']=='historical' and task['kind']=='plan_campaign':
            result=history.plan(task['payload']['target_start'],task['payload']['target_end'])
            history.task_update(task,'completed',result)
            history.event(task['id'],'historical','plan_created','completed',result)
        elif task['role']=='normalization':
            normalization.process(task)
        elif task['role']=='fulltext':
            with acquisition.request_activity() as activity:
                task['_fulltext_request_activity']=activity
                try:
                    fulltext(task)
                finally:
                    ticket=task.get('_fulltext_budget_ticket')
                    if ticket and activity['attempts']==0:
                        from .fulltext_runtime import refund_unstarted
                        refund_unstarted(ticket,acquisition.AcquisitionError(
                            'No network attempt began in this dispatch',code='source_not_started',request_started=False))
        elif task['role']=='linking':
            link(task)
        elif task['role']=='github':
            from .github_partitions import process as github_process
            github_process(task)
        else:
            raise ValueError('Unknown pipeline task role')
    except Exception as exc:
        if (task.get('_fulltext_budget_ticket')
                and not task.get('_fulltext_request_activity',{}).get('attempts')):
            from .fulltext_runtime import refund_unstarted
            refund_unstarted(task['_fulltext_budget_ticket'],exc)
        source_wait=(getattr(exc,'code',None)=='provider_busy' or (getattr(exc,'code',None)=='rate_limited' and getattr(exc,'request_started',None) is False))
        retry=task['retry_count']+(0 if source_wait else 1)
        error={'code':getattr(exc,'code',type(exc).__name__),'message':str(exc)[:600],'attempt':retry}
        store.one('UPDATE pipeline_queue SET retry_count=%s WHERE id=%s RETURNING id',(retry,task['id']))
        delay=max(15 if source_wait else min(86400,30*2**min(10,retry)),int(getattr(exc,'retry_after',0) or 0))
        from .provider_wait import provider_wait_delay
        delay=provider_wait_delay(exc,delay)
        history.task_update(task,'retry_wait',error=error,delay=delay)
        history.event(task['id'],task['role'],'failed','retry_wait',error)


def pulse(role,owner,stop):
    while not stop.wait(10):
        try:
            store.one('''INSERT INTO service_runtime(id,pid,details) VALUES(%s,%s,%s)
                ON CONFLICT(id) DO UPDATE SET pid=excluded.pid,heartbeat=now(),details=excluded.details RETURNING id''',
                (role,os.getpid(),Jsonb({'role':role,'owner':owner,'state':'alive','not_proof_of_data_production':True})))
            store.one("UPDATE pipeline_queue SET heartbeat=now() WHERE role=%s AND claimed_by=%s AND state='running' RETURNING id",(role,owner))
            store.one("UPDATE historical_partitions SET heartbeat=now() WHERE claimed_by=%s AND state='running' RETURNING id",(owner,))
            store.one("UPDATE research_jobs SET heartbeat=now() WHERE processing_role=%s AND claimed_by=%s AND status='running' RETURNING id",(role,owner))
        except Exception:
            LOG.exception('Role heartbeat unavailable: %s',role)


def loop(role,stop):
    if role not in ROLES:
        raise ValueError('Unknown worker role')
    owner=role+':'+str(os.getpid())
    with store.connection() as lock:
        lock.autocommit=True
        lock_id=1879100+ROLES.index(role)
        if not lock.execute('SELECT pg_try_advisory_lock(%s) AS acquired',(lock_id,)).fetchone()['acquired']:
            return
        history.recover(role)
        store.one("""UPDATE research_jobs SET status=CASE requested_action WHEN 'pause' THEN 'paused'
             WHEN 'cancel' THEN 'cancelled' ELSE 'queued' END,requested_action=NULL,claimed_by=NULL
             WHERE processing_role=%s AND status='running'
             AND NOT EXISTS(SELECT 1 FROM pipeline_queue q WHERE q.id=research_jobs.id)
             AND NOT EXISTS(SELECT 1 FROM historical_partitions p WHERE p.id=research_jobs.id)
             RETURNING id""",(role,))
        heartbeat=threading.Thread(target=pulse,args=(role,owner,stop),daemon=True);heartbeat.start()
        if role=='linking':
            # Complete source comparisons can run for many minutes. Keep
            # independent source samples and ordinary links moving under the
            # same role leader, heartbeat, provider locks and retry semantics.
            lanes=(('acceptance',{'kinds':['coverage_acceptance']}),
                   ('audit',{'kinds':['coverage_audit']}),
                   ('analysis',{'kinds':['technical_analysis']}),
                   ('general',{'exclude_kinds':['coverage_acceptance','coverage_audit','technical_analysis']}))
            with ThreadPoolExecutor(max_workers=4,thread_name_prefix='linking') as pool:
                pending={}
                while not stop.is_set():
                    lock.execute('SELECT 1')
                    for done in tuple(pending):
                        if done.done():done.result();pending.pop(done)
                    for lane,filters in lanes:
                        if lane not in pending.values():
                            task=history.claim_pipeline(role,owner,**filters)
                            if task:pending[pool.submit(process,task)]=lane
                    stop.wait(0.2 if pending else 1)
            return
        if role=='historical':
            # Source requests to distinct providers can progress independently;
            # every arXiv/GitHub call still uses the shared provider lock/cooldown.
            local_kinds=['bulk_snapshot_scan','snapshot_existing_date_repair','fulltext_equivalence_maintenance','fulltext_html_parse_upgrade']
            reference_kinds=['independent_census']
            with ThreadPoolExecutor(max_workers=4,thread_name_prefix='history') as pool:
                pending={}
                while not stop.is_set():
                    lock.execute('SELECT 1')
                    for done in tuple(pending):
                        if done.done():done.result();pending.pop(done)
                    if len(pending)<4 and 'oai' not in pending.values():
                        partition=history.claim_partition(role,owner)
                        if partition:pending[pool.submit(history.harvest,partition)]='oai'
                    # Local ZIP scanning has no upstream requests; one slow
                    # proceedings HTTP call must not block its durable batches.
                    if len(pending)<4 and 'local' not in pending.values():
                        task=history.claim_pipeline(role,owner,kinds=local_kinds)
                        if task:pending[pool.submit(process,task)]='local'
                    # Source population comparisons must continue even while
                    # hundreds of official event pages are also being expanded.
                    if len(pending)<4 and 'reference' not in pending.values():
                        task=history.claim_pipeline(role,owner,kinds=reference_kinds)
                        if task:pending[pool.submit(process,task)]='reference'
                    if len(pending)<4 and 'pipeline' not in pending.values():
                        task=history.claim_pipeline(role,owner,exclude_kinds=local_kinds+reference_kinds)
                        if task:pending[pool.submit(process,task)]='pipeline'
                    stop.wait(0.2 if pending else 1)
            return
        if role=='normalization':
            # One role leader, several independent SKIP LOCKED task claims.
            # A page is owned by exactly one thread and retains its own cursor.
            count=max(1,min(6,int(os.getenv('RT_NORMALIZATION_CONCURRENCY','3'))))
            with ThreadPoolExecutor(max_workers=count,thread_name_prefix='metadata') as pool:
                pending=set()
                while not stop.is_set():
                    lock.execute('SELECT 1')
                    for done in tuple(pending):
                        if done.done():done.result();pending.remove(done)
                    while len(pending)<count:
                        task=history.claim_pipeline(role,owner)
                        if not task:break
                        pending.add(pool.submit(process,task))
                    stop.wait(0.1 if pending else 1)
            return
        while not stop.is_set():
            # Check lock connection; a DB restart must not leave an unowned worker.
            lock.execute('SELECT 1')
            if role=='fulltext':
                from .metadata_priority import pause_seconds
                priority_wait=pause_seconds()
                if priority_wait:
                    stop.wait(priority_wait);continue
                from .fulltext_runtime import budget_available
                available,delay=budget_available()
                if not available:
                    # Do not rewrite every queued paper into budget_wait while
                    # no attempt can start. Heartbeat runs independently.
                    stop.wait(min(30,delay));continue
            did_work=False
            task=history.claim_pipeline(role,owner)
            if task:
                process(task);did_work=True
                if task['payload'].get('force') or task['payload'].get('priority')=='user_requested':
                    continue
            if role in ('historical','incremental'):
                if role=='incremental':
                    history.schedule_incremental()
                partition=history.claim_partition(role,owner)
                if partition:
                    history.harvest(partition);did_work=True
            if role in ('incremental','github','fulltext') and (not did_work or role=='fulltext'):
                # Legacy tasks stay in the same DB and continue in the right pool.
                legacy=worker.claim(role)
                if legacy:
                    if role=='fulltext':
                        allowed,delay=reserve_budget(role)
                        if not allowed:
                            worker.finish(legacy['id'],'retry_wait',{'code':'daily_budget_wait'},delay)
                            continue
                    worker.run_job(legacy,stop);did_work=True
            if not did_work:
                stop.wait(1)
        lock.execute('SELECT pg_advisory_unlock(%s)',(lock_id,))
