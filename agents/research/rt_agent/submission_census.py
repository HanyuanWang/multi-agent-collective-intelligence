"""Independent category/submission-month reference and post-comparison repairs.

Reference pages retain every source ID and immutable raw response. They do not
insert papers. Only after the source enumeration is committed and the index is
compared may a separate repair task fetch explicit missing IDs. A local row
count is never the expected population. All verification is scoped and dated.
"""
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
from .storage_paths import stored_path
from functools import lru_cache
from contextlib import contextmanager
import hashlib
import logging
import re
import time
from defusedxml import ElementTree as SafeET
from psycopg.types.json import Jsonb
from . import acquisition,arxiv_monitor,history,monitor_store as ms,store

API_WINDOW=30000
PAGE_SIZE=1000
CLOCK_POLICY_URL='https://info.arxiv.org/help/api/user-manual.html#3311-title-id-link-and-updated'
CLOCK_POLICY='arxiv-query-feed-documented-local-midnight-v1'


def _task(conn,scope_id):
    return history.enqueue(conn,'historical','independent_census','submission-census:'+scope_id,{'census_id':scope_id})


def _create(conn,campaign_id,category,start,end,parent=None,root=None):
    identity=ms.digest(['submission-census-v1',campaign_id,category,str(start),str(end)])
    existing=conn.execute('SELECT id FROM submission_census_scopes WHERE identity_key=%s',(identity,)).fetchone()
    if existing:
        return existing['id']
    sid=store.identifier()
    conn.execute('''INSERT INTO submission_census_scopes(id,campaign_id,root_id,parent_id,identity_key,category,start_date,end_date)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s)''',
                 (sid,campaign_id,root or sid,parent,identity,category,start,end))
    _task(conn,sid)
    return sid


def seed(campaign_id,categories=None):
    """Create all frozen category/month scopes, including clipped boundary days."""
    campaign=store.one('SELECT * FROM historical_campaigns WHERE id=%s',(campaign_id,))
    if not campaign:raise ValueError('Existing historical campaign required')
    categories=categories or [row['category'] for row in store.rows(
       'SELECT DISTINCT category FROM historical_partitions WHERE campaign_id=%s',(campaign_id,))]
    identifiers=[]
    with store.connection() as conn:
        for category in categories:
            for start,end in history.month_ranges(campaign['target_start'],campaign['target_end']):
                identifiers.append(_create(conn,campaign_id,category,start,end))
    return {'campaign_id':campaign_id,'monthly_scopes':len(identifiers),'scope_ids':identifiers,
            'category_count':len(categories),'source':'official arXiv API independent submission-date census',
            'local_counts_are_not_denominators':True}


def _row(scope_id):
    return store.one('SELECT * FROM submission_census_scopes WHERE id=%s',(scope_id,))


def _timestamp(value):
    if isinstance(value,datetime):return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        value=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    except (TypeError,ValueError):return None


@lru_cache(maxsize=2048)
def _raw_feed_updated(path,digest,mtime_ns,size):
    """Immutable source bytes authenticate the original timezone/literal."""
    raw=stored_path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=digest:return None
    try:return SafeET.fromstring(raw).findtext('{http://www.w3.org/2005/Atom}updated')
    except Exception:return None


def _feed_updated(coverage):
    value=coverage.get('feed_updated_at') or coverage.get('source_feed_updated_at')
    if value is not None:return value
    raw_path=coverage.get('raw_path')
    if not raw_path:return None
    path=stored_path(raw_path).resolve();data=(store.ROOT/'data').resolve()
    approved=path.is_relative_to(data) or acquisition.allowed_raw_path(path)
    if not approved or not path.is_file() or path.stat().st_size>20_000_000:return None
    digest=coverage.get('raw_sha256')
    if not isinstance(digest,str) or not re.fullmatch('[a-f0-9]{64}',digest):return None
    stat=path.stat()
    return _raw_feed_updated(str(path),digest,stat.st_mtime_ns,stat.st_size)


def _index_clock(coverage):
    """Only a documented source-local midnight is a daily boundary marker.

    The API manual describes query-feed metadata, not a global transactional
    index generation. Native non-midnight response times remain source evidence
    but cannot invalidate every successive page. Never round/truncate a value.
    """
    value=_feed_updated(coverage)
    if value is not None:coverage.setdefault('source_feed_updated_at',value)
    coverage['source_feed_clock_policy']=CLOCK_POLICY
    # Check the literal before UTC conversion. DB timestamptz values no longer
    # retain the original timezone; even their apparent midnight is no proof.
    if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T00:00:00(?:\.0+)?(?:Z|[+-]\d{2}:\d{2})',value.strip()):return None
    clock=_timestamp(value.strip())
    return clock.astimezone(timezone.utc) if clock and clock.utcoffset() is not None else None


def _reference_clock(row):
    """Revalidate current-generation original literals, including old DB clocks."""
    pages=store.rows('''SELECT coverage->>'feed_updated_at' feed_updated_at,
        coverage->>'source_feed_updated_at' source_feed_updated_at,raw_path,raw_sha256
        FROM submission_census_pages WHERE scope_id=%s AND generation=%s ORDER BY created_at''',
        (row['id'],row['generation']))
    clocks={clock for page in pages if (clock:=_index_clock(page)) is not None}
    if len(clocks)>1:
        raise acquisition.AcquisitionError('Documented daily source clocks disagree within the reference generation',code='source_index_snapshot_changed')
    return next(iter(clocks),None)


def _current_date_policy(row):
    """Old 23:59 references cannot prove a complete calendar date interval.

    Query-policy changes require a new generation; original pages remain intact.
    A fresh scope with no pages is eligible to begin, never already verified.
    """
    policy=getattr(arxiv_monitor,'DATE_SCOPE_POLICY','utc-calendar-half-open-v2')
    pages=store.one('''SELECT count(*) total,
        count(*) FILTER(WHERE coverage->>'calendar_date_policy'=%s) current
        FROM submission_census_pages WHERE scope_id=%s AND generation=%s''',
        (policy,row['id'],row['generation']))
    if pages['total']:
        return pages['total']==pages['current']
    if row['source_complete'] or row['page_count'] or row['source_ids'] or row['cursor']:
        return False
    return True


def _actual_reference_change(row,inspection):
    """A new normalization timestamp alone is not a new source population.

    Callers have just rerun the full two-way source-ID, date and category checks.
    Every semantic difference still invalidates the prior verification.
    """
    return (not row['source_complete'] or row['source_total'] is None
        or len(set(row['source_ids']))!=row['source_total']
        or any(inspection[key] for key in ('missing_ids','pending_normalization_ids',
          'date_unverified_ids','scope_mismatch_ids','source_reference_missing_ids','post_reference_update_ids')))


def _inspect_reference(row):
    expected=set(row['source_ids']);keys=['arxiv:'+identifier for identifier in sorted(expected)]
    fields='''c.candidate_key,jsonb_build_object('categories',c.metadata->'categories','oai_datestamp',c.metadata->'oai_datestamp') metadata,
              s.normalization_status,s.first_submitted_at,s.latest_version_at,
              s.submission_date_status,jsonb_build_object('source_url',s.submission_date_evidence->'source_url') submission_date_evidence,s.normalized_at'''
    observations=store.rows('SELECT '+fields+''' FROM research_candidates c
               LEFT JOIN paper_index_state s ON s.candidate_id=c.id WHERE c.candidate_key=ANY(%s)''',(keys,)) if keys else []
    # Two-way set reconciliation: source IDs being present does not prove the
    # source reference included every independently known, strongly dated work.
    universe=store.rows('''WITH dated AS MATERIALIZED (
       SELECT s.candidate_id,s.normalization_status,s.first_submitted_at,s.latest_version_at,
         s.submission_date_status,
         jsonb_build_object('source_url',s.submission_date_evidence->'source_url') submission_date_evidence,
         s.normalized_at
       FROM paper_index_state s
       WHERE s.normalization_status='normalized'
         AND s.submission_date_status IN ('verified_v1_history','verified_submission_history','verified_snapshot_v1_history')
         AND s.submission_date_evidence->>'source_url' IS NOT NULL
         AND s.first_submitted_at BETWEEN %s AND %s
       ) SELECT c.candidate_key,
         jsonb_build_object('categories',c.metadata->'categories','oai_datestamp',c.metadata->'oai_datestamp') metadata,
         d.normalization_status,d.first_submitted_at,d.latest_version_at,d.submission_date_status,
         d.submission_date_evidence,d.normalized_at
       FROM dated d CROSS JOIN LATERAL (
         SELECT c.candidate_key,c.metadata FROM research_candidates c
         WHERE c.id=d.candidate_id AND c.kind='paper' AND c.candidate_key LIKE 'arxiv:%%'
           AND c.metadata->'categories' ? %s
         LIMIT 1
       ) c''',
        (row['start_date'],row['end_date'],row['category']))
    return _compare_reference(row,observations,universe,_reference_clock(row))


def _compare_reference(row,observations,universe,daily_clock):
    """The same exact comparison for single and snapshot-batched reads."""
    expected=set(row['source_ids'])
    present={r['candidate_key'][6:] for r in observations}
    normalized={r['candidate_key'][6:] for r in observations if r['normalization_status']=='normalized'}
    missing=sorted(expected-present);pending=sorted((expected&present)-normalized)
    date_unverified=[];scope_mismatch=[]
    for observation in observations:
        identifier=observation['candidate_key'][6:];first=observation['first_submitted_at'];proof=observation['submission_date_evidence'] or {}
        if observation['submission_date_status'] not in ('verified_v1_history','verified_submission_history','verified_snapshot_v1_history') or not first or not proof.get('source_url'):
            date_unverified.append(identifier)
        elif not row['start_date']<=first<=row['end_date']:scope_mismatch.append(identifier)
        categories=observation['metadata'].get('categories') or []
        if categories and row['category'] not in categories:scope_mismatch.append(identifier)
    receipts=[stamp for key in ('first_checked_at','last_checked_at') if (stamp:=_timestamp(row.get(key))) is not None]
    clock=daily_clock or min(receipts,default=None)
    if clock:clock=clock.astimezone(timezone.utc)
    reference_missing=[];post_updates=[]
    for observation in universe:
        identifier=observation['candidate_key'][6:]
        if identifier in expected:continue
        latest=observation['latest_version_at'];modified=observation['metadata'].get('oai_datestamp')
        try:modified_day=date.fromisoformat(str(modified)[:10]) if modified else None
        except ValueError:modified_day=None
        updated_later=bool(clock and ((latest and latest>clock) or (modified_day and modified_day>clock.date())))
        (post_updates if updated_later else reference_missing).append(identifier)
    witness=max((r['normalized_at'] for r in observations+universe if r['normalized_at']),default=None)
    return {'missing_ids':missing,'pending_normalization_ids':pending,'date_unverified_ids':sorted(set(date_unverified)),
       'scope_mismatch_ids':sorted(set(scope_mismatch)),'source_reference_missing_ids':sorted(set(reference_missing)),
       'post_reference_update_ids':sorted(set(post_updates)),'latest_relevant_normalization_at':witness,
       'normalization_changed_since_verification':bool(row['verified_at'] and witness and witness>row['verified_at']),
       'reference_as_of':clock,'reference_time_basis':'source_feed_daily_midnight_marker' if daily_clock else 'first_HTTP_receipt_no_source_index_clock'}


@contextmanager
def _inspection_connection(connection=None):
    if connection is None:
        with store.connection() as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            conn.execute("SET LOCAL statement_timeout='30s'")
            conn.execute("SET LOCAL work_mem='32MB'")
            yield conn
    else:
        state=connection.execute("SELECT current_setting('transaction_isolation') isolation,current_setting('transaction_read_only') read_only").fetchone()
        if state['isolation']!='repeatable read' or state['read_only']!='on':
            raise ValueError('Shared inspection connection requires REPEATABLE READ READ ONLY')
        yield connection


def _inspect_reference_batch(rows,connection=None):
    """Read each date interval once, then compare every original source scope.

    This does not reuse old verification, filter expected source IDs, repair
    records, or infer a denominator. All candidate/date/category observations
    are fresh in one repeatable-read, read-only snapshot. Memory is bounded to
    one month of projected metadata; original source IDs remain per scope.
    """
    if not rows:return {},{}
    from collections import defaultdict
    policy=getattr(arxiv_monitor,'DATE_SCOPE_POLICY','utc-calendar-half-open-v2')
    groups=defaultdict(list)
    for row in rows:groups[(row['start_date'],row['end_date'])].append(row)
    scope_ids=[r['id'] for r in rows];policies={};checks={}
    fields="""c.candidate_key,jsonb_build_object('categories',c.metadata->'categories','oai_datestamp',c.metadata->'oai_datestamp') metadata,
      s.normalization_status,s.first_submitted_at,s.latest_version_at,s.submission_date_status,
      jsonb_build_object('source_url',s.submission_date_evidence->'source_url') submission_date_evidence,s.normalized_at"""
    with _inspection_connection(connection) as conn:
        current={r['id']:r for r in conn.execute('SELECT * FROM submission_census_scopes WHERE id=ANY(%s)',(scope_ids,)).fetchall()}
        for row in rows:
            fresh=current.get(row['id'])
            if not fresh or any(fresh[k]!=row[k] for k in ('generation','cursor','source_total','source_ids','source_complete','verified_at','state')):
                raise acquisition.AcquisitionError('Source generation changed before snapshot comparison; retain all references and retry',code='census_reference_changed_during_bulk_inspection')
        page_groups=defaultdict(list)
        for page in conn.execute('''SELECT p.scope_id,p.coverage->>'feed_updated_at' feed_updated_at,
          p.coverage->>'source_feed_updated_at' source_feed_updated_at,p.raw_path,p.raw_sha256,
          p.coverage->>'calendar_date_policy' date_policy
          FROM submission_census_pages p JOIN submission_census_scopes s ON s.id=p.scope_id AND s.generation=p.generation
          WHERE s.id=ANY(%s) ORDER BY p.created_at''',(scope_ids,)).fetchall():
            page_groups[page['scope_id']].append(page)
        clocks={}
        for row in rows:
            pages=page_groups[row['id']]
            policies[row['id']]=all(p['date_policy']==policy for p in pages) if pages else not any((row['source_complete'],row['page_count'],row['source_ids'],row['cursor']))
            values={clock for page in pages if (clock:=_index_clock(page)) is not None}
            if len(values)>1:
                raise acquisition.AcquisitionError('Documented daily source clocks disagree within the reference generation',code='source_index_snapshot_changed')
            clocks[row['id']]=next(iter(values),None)
        for (start,end),scopes in groups.items():
            interval_started=time.perf_counter()
            source_ids=set().union(*(set(r['source_ids']) for r in scopes))
            dated=conn.execute('''SELECT s.candidate_id,s.normalization_status,s.first_submitted_at,s.latest_version_at,s.submission_date_status,
                jsonb_build_object('source_url',s.submission_date_evidence->'source_url') submission_date_evidence,s.normalized_at
              FROM paper_index_state s WHERE s.normalization_status='normalized'
                AND s.submission_date_status IN ('verified_v1_history','verified_submission_history','verified_snapshot_v1_history')
                AND s.submission_date_evidence->>'source_url' IS NOT NULL AND s.first_submitted_at BETWEEN %s AND %s''',(start,end)).fetchall()
            by_id={row['candidate_id']:row for row in dated};ids=sorted(by_id);universe=[]
            # Bounded bitmap-capable PK reads avoid thousands of random lateral
            # heap/TOAST fetches competing with ingestion on a cold disk.
            for offset in range(0,len(ids),2000):
                for candidate in conn.execute('''SELECT c.id,c.candidate_key,
                  jsonb_build_object('categories',c.metadata->'categories','oai_datestamp',c.metadata->'oai_datestamp') metadata
                  FROM research_candidates c WHERE c.id=ANY(%s) AND c.kind='paper' AND c.candidate_key LIKE 'arxiv:%%' ''',
                  (ids[offset:offset+2000],)).fetchall():
                    state=dict(by_id[candidate['id']]);state.pop('candidate_id')
                    universe.append(dict(state,candidate_key=candidate['candidate_key'],metadata=candidate['metadata']))
            source_rows={r['candidate_key'][6:]:r for r in universe}
            # Most expected IDs are already in that universe. Fetch every
            # remaining expected ID independently, including weak/missing dates
            # or out-of-range dates; none may be hidden by the date prefilter.
            keys=['arxiv:'+v for v in sorted(source_ids-source_rows.keys())]
            for offset in range(0,len(keys),2000):
                for observed in conn.execute('SELECT '+fields+''' FROM research_candidates c LEFT JOIN paper_index_state s
                  ON s.candidate_id=c.id WHERE c.candidate_key=ANY(%s)''',(keys[offset:offset+2000],)).fetchall():
                    source_rows[observed['candidate_key'][6:]]=observed
            categories={r['category'] for r in scopes};by_category={c:[] for c in categories}
            for observed in universe:
                tags=observed['metadata'].get('categories')
                for category in categories:
                    if (isinstance(tags,(list,dict)) and category in tags) or (isinstance(tags,str) and category==tags):
                        by_category[category].append(observed)
            for row in scopes:
                observations=[source_rows[v] for v in set(row['source_ids']) if v in source_rows]
                checks[row['id']]=_compare_reference(row,observations,by_category[row['category']],clocks[row['id']])
            logging.getLogger(__name__).info('Fresh census snapshot %s..%s scopes=%d source_ids=%d universe=%d seconds=%.3f',
              start,end,len(scopes),len(source_ids),len(universe),time.perf_counter()-interval_started)
    return checks,policies


def _update_task(conn,task,state,cursor=None,error=None,delay=0):
    conn.execute('''UPDATE pipeline_queue SET state=%s,cursor=COALESCE(%s,cursor),error=%s,
        claimed_by=NULL,next_run_at=now()+(%s*interval '1 second'),
        completed_at=CASE WHEN %s='completed' THEN now() ELSE NULL END WHERE id=%s''',
        (state,Jsonb(cursor) if cursor is not None else None,Jsonb(error) if error else None,delay,state,task['id']))


def _fail_source(task,row,code,details,delay=86400):
    """Preserve old page generations; a changed source starts a fresh reference."""
    error={'code':code,**details}
    with store.connection() as conn:
        conn.execute('''UPDATE submission_census_scopes SET state='source_changed',generation=generation+1,
          cursor='{}',source_total=NULL,source_ids='[]',source_complete=false,page_count=0,error=%s,
          verified_at=NULL,reference_index_updated_at=NULL,first_checked_at=NULL,last_checked_at=NULL,updated_at=now() WHERE id=%s''',(Jsonb(error),row['id']))
        _update_task(conn,task,'retry_wait',{},error,delay)
    history.event(task['id'],'historical','submission_census_source_changed','retry_wait',error)


def _split(conn,row,task):
    if row['start_date']==row['end_date']:
        error={'code':'single_day_api_window_exceeded','source_total':row['source_total'],
               'message':'No fabricated complete result beyond the official API search window'}
        conn.execute("UPDATE submission_census_scopes SET state='needs_review',error=%s,updated_at=now() WHERE id=%s",(Jsonb(error),row['id']))
        _update_task(conn,task,'needs_review',error=error)
        return
    middle=row['start_date']+(row['end_date']-row['start_date'])//2
    children=[_create(conn,row['campaign_id'],row['category'],start,end,row['id'],row['root_id'])
              for start,end in ((row['start_date'],middle),(middle+timedelta(days=1),row['end_date']))]
    conn.execute("UPDATE submission_census_scopes SET state='split_waiting',source_complete=false,updated_at=now() WHERE id=%s",(row['id'],))
    _update_task(conn,task,'waiting_children',{'child_scopes':children},delay=5)


def reconcile(task,row=None):
    row=row or _row(task['payload']['census_id'])
    if not row['source_complete']:
        raise ValueError('A complete independent reference must be committed before reconciliation')
    if not _current_date_policy(row):
        raise ValueError('Legacy date-boundary references require a retained new source generation')
    expected=set(row['source_ids']);inspection=_inspect_reference(row)
    missing=inspection['missing_ids'];pending=inspection['pending_normalization_ids']
    date_unverified=inspection['date_unverified_ids'];scope_mismatch=inspection['scope_mismatch_ids']
    reference_missing=inspection['source_reference_missing_ids'];post_updates=inspection['post_reference_update_ids']
    reference_refresh=bool(reference_missing or post_updates)
    verified=not any((missing,pending,date_unverified,scope_mismatch,reference_missing,post_updates)) and row['source_total'] is not None and len(expected)==row['source_total']
    state='verified' if verified else 'reference_refresh_needed' if reference_refresh else 'source_scope_mismatch' if scope_mismatch else 'gaps_found'
    with store.connection() as conn:
        # Comparison is persisted before any repair job can become claimable.
        conn.execute('''UPDATE submission_census_scopes SET state=%s,missing_ids=%s,pending_normalization_ids=%s,date_unverified_ids=%s,scope_mismatch_ids=%s,
             source_reference_missing_ids=%s,post_reference_update_ids=%s,
             error=NULL,verified_at=CASE WHEN %s THEN now() ELSE NULL END,last_reconciled_at=now(),updated_at=now() WHERE id=%s''',
             (state,Jsonb(missing),Jsonb(pending),Jsonb(date_unverified),Jsonb(scope_mismatch),Jsonb(reference_missing),Jsonb(post_updates),verified,row['id']))
        for offset in range(0,len(missing),100):
            batch=missing[offset:offset+100]
            history.enqueue(conn,'historical','census_gap_repair','census-gap:'+ms.digest([row['id'],row['generation'],batch]),
              {'census_id':row['id'],'generation':row['generation'],'ids':batch,
               'reference_recorded_before_repair':True,'reference_scope':{'category':row['category'],
                    'start_date':str(row['start_date']),'end_date':str(row['end_date'])}})
        for offset in range(0,len(date_unverified),100):
            batch=date_unverified[offset:offset+100]
            # Only initial insertion receives the bulk-coalescing grace period.
            # Reconciliation runs every minute; extending an existing queued
            # task by 15 minutes on each pass would prevent GetRecord forever.
            # ON CONFLICT leaves existing due dates, cooldowns and manual states
            # untouched, including a concurrently inserted identical proof.
            conn.execute('''INSERT INTO pipeline_queue(id,role,kind,identity_key,payload,next_run_at)
                VALUES(%s,'historical','arxiv_record_repair',%s,%s,now()+interval '15 minutes')
                ON CONFLICT(identity_key) DO NOTHING''',
               (store.identifier(),'census-date-proof:'+ms.digest(batch),
                Jsonb({'ids':batch,'census_id':row['id'],'reference_recorded_before_repair':True,'force':False,
                 'reason':'First submission requires Raw v1 or official abstract submission-history evidence'})))
        _update_task(conn,task,'completed' if verified else 'retry_wait' if reference_refresh else 'needs_review' if scope_mismatch else 'retry_wait',
                     {'source_complete':True,'census_id':row['id']},delay=0 if verified else 86400 if reference_refresh else 60)
    history.event(task['id'],'historical','submission_census_compared',state,
       {'census_id':row['id'],'category':row['category'],'start_date':str(row['start_date']),'end_date':str(row['end_date']),
        'source_total':row['source_total'],'source_unique_ids':len(expected),'missing_ids':missing,
        'pending_normalization_count':len(pending),'reference_complete':True,
        'date_unverified_ids':date_unverified,'scope_mismatch_ids':scope_mismatch,
        'source_reference_missing_ids':reference_missing,'post_reference_update_ids':post_updates,
        'reference_as_of':str(inspection['reference_as_of']),'reference_time_basis':inspection['reference_time_basis'],
        'denominator_basis':'Independent official API result IDs; never local record count'})
    return {'state':state,'source_total':row['source_total'],'missing_ids':missing,'pending_normalization_ids':pending,
            'date_unverified_ids':date_unverified,'scope_mismatch_ids':scope_mismatch,
            'source_reference_missing_ids':reference_missing,'post_reference_update_ids':post_updates}


def _aggregate(task,row):
    children=store.rows('SELECT * FROM submission_census_scopes WHERE parent_id=%s ORDER BY start_date',(row['id'],))
    if len(children)!=2:
        raise ValueError('Census split tree lost a durable child scope')
    old_policy=[child for child in children if not _current_date_policy(child)]
    if old_policy:
        with store.connection() as conn:
            for child in old_policy:
                tid=_task(conn,child['id'])
                conn.execute("""UPDATE pipeline_queue SET state=CASE WHEN state='running' THEN state ELSE 'queued' END,
                  next_run_at=now(),completed_at=NULL WHERE id=%s
                  AND state NOT IN ('paused','cancelled','canceled')""",(tid,))
        history.task_update(task,'waiting_children',delay=5)
        return
    if any(child['state'] in ('needs_review','source_scope_mismatch') for child in children):
        error={'code':'census_child_unverifiable','children':[child['id'] for child in children]}
        with store.connection() as conn:
            conn.execute("UPDATE submission_census_scopes SET state='needs_review',error=%s,updated_at=now() WHERE id=%s",(Jsonb(error),row['id']))
            _update_task(conn,task,'needs_review',error=error)
        return
    if not all(child['source_complete'] and child['source_total'] is not None for child in children):
        history.task_update(task,'waiting_children',delay=15)
        return
    expected=set().union(*(set(child['source_ids']) for child in children));total=sum(child['source_total'] for child in children)
    if len(expected)!=total or (row['source_total'] is not None and row['source_total']!=total):
        return _fail_source(task,row,'partition_reference_inconsistent',
            {'initial_total':row['source_total'],'child_total':total,'unique_ids':len(expected)})
    with store.connection() as conn:
        conn.execute('''UPDATE submission_census_scopes SET source_complete=true,source_total=%s,source_ids=%s,
                       last_checked_at=(SELECT max(last_checked_at) FROM submission_census_scopes WHERE parent_id=%s),
                       state='source_enumerated',updated_at=now() WHERE id=%s''',(total,Jsonb(sorted(expected)),row['id'],row['id']))
    return reconcile(task,_row(row['id']))


def invalidate_changed(campaign_id):
    """Requeue stale proofs; normalization time is a witness, never a denominator."""
    changed=[]
    rows=store.rows("SELECT * FROM submission_census_scopes WHERE campaign_id=%s AND state='verified' ORDER BY start_date",(campaign_id,))
    batched,policies=_inspect_reference_batch(rows) if len(rows)>32 else ({},{})
    for row in rows:
        policy_current=policies[row['id']] if row['id'] in policies else _current_date_policy(row)
        inspection=batched[row['id']] if row['id'] in batched else _inspect_reference(row)
        altered=not policy_current or _actual_reference_change(row,inspection)
        if not altered:continue
        with store.connection() as conn:
            has_children=conn.execute('SELECT EXISTS(SELECT 1 FROM submission_census_scopes WHERE parent_id=%s) children',(row['id'],)).fetchone()['children']
            updated=conn.execute('''UPDATE submission_census_scopes SET state=%s,source_complete=CASE WHEN %s THEN false ELSE source_complete END,
                verified_at=NULL,updated_at=now() WHERE id=%s AND generation=%s AND state='verified'
                AND verified_at IS NOT DISTINCT FROM %s RETURNING id''',
                ('split_waiting' if has_children else 'gaps_found',has_children,row['id'],row['generation'],row['verified_at'])).fetchone()
            # A long whole-campaign inspection may overlap a native refreshed
            # generation. Never downgrade that newer proof with an old row.
            if not updated:continue
            tid=_task(conn,row['id'])
            conn.execute("""UPDATE pipeline_queue SET state=CASE WHEN state='running' THEN state ELSE 'queued' END,
                next_run_at=now(),completed_at=NULL WHERE id=%s AND state NOT IN ('paused','cancelled','canceled')""",(tid,))
        changed.append({'census_id':row['id'],'task_id':tid,'category':row['category'],'start_date':str(row['start_date']),
            'end_date':str(row['end_date']),'reason':'date_query_policy_changed' if not policy_current else 'two_way_reference_or_date_changed',
            'date_unverified_ids':inspection['date_unverified_ids'],'source_reference_missing_ids':inspection['source_reference_missing_ids'],
            'post_reference_update_ids':inspection['post_reference_update_ids']})
    return {'campaign_id':campaign_id,'invalidated_scopes':len(changed),'scopes':changed}


def process(task):
    """One durable reference page per dispatch; native scheduling owns retries."""
    row=_row(task['payload']['census_id'])
    if not row:raise ValueError('Census scope is missing')
    if not _current_date_policy(row):
        return _fail_source(task,row,'calendar_date_query_policy_changed',
            {'message':'Legacy 23:59 query omits final-minute seconds; re-enumerate a complete half-open UTC calendar interval. Original page generations are retained.',
             'required_policy':getattr(arxiv_monitor,'DATE_SCOPE_POLICY','utc-calendar-half-open-v2')},delay=0)
    if row['state']=='reference_refresh_needed':
        with store.connection() as conn:
            conn.execute('''UPDATE submission_census_scopes SET generation=generation+1,state='queued',cursor='{}',
               source_total=NULL,source_ids='[]',source_complete=false,page_count=0,reference_index_updated_at=NULL,
               first_checked_at=NULL,last_checked_at=NULL,verified_at=NULL WHERE id=%s''',(row['id'],))
        row=_row(row['id'])
    if row['source_complete']:return reconcile(task,row)
    if row['state']=='split_waiting':return _aggregate(task,row)
    scope={'provider':'arxiv_api','categories':[row['category']],
       'start_date':str(row['start_date']),'end_date':str(row['end_date']),
       'sort_by':'submittedDate','sort_order':'ascending'}
    page_size=task['payload'].get('source_page_size',PAGE_SIZE)
    if type(page_size) is not int or not 1<=page_size<=PAGE_SIZE:
        raise ValueError('Census source_page_size must be1..'+str(PAGE_SIZE))
    try:
        found=arxiv_monitor.discover(scope,row['cursor'],limit=page_size)
    except Exception as exc:
        with store.connection() as conn:
            conn.execute('''UPDATE submission_census_scopes SET error=%s,updated_at=now() WHERE id=%s''',
              (Jsonb({'code':getattr(exc,'code',type(exc).__name__),'message':str(exc)[:600]}),row['id']))
        raise
    coverage=dict(found['coverage']);total=coverage.get('total_reported');index_clock=_index_clock(coverage)
    previous_index_clock=_reference_clock(row)
    if isinstance(total,bool) or not isinstance(total,int) or total<0:
        raise acquisition.AcquisitionError('Official census returned no valid source denominator',code='census_total_missing')
    ids=[c['metadata']['canonical_arxiv_id'] for c in found['candidates']]
    unparsed=coverage.get('unparsed_entries') or []
    page_key=ms.digest([row['cursor'],coverage['raw_sha256']]);expected=set(row['source_ids'])|set(ids)
    inconsistent=row['source_total'] is not None and row['source_total']!=total
    terminal=bool(found['exhausted'])
    with store.connection() as conn:
        live=conn.execute('SELECT * FROM submission_census_scopes WHERE id=%s FOR UPDATE',(row['id'],)).fetchone()
        if live['generation']!=row['generation'] or live['cursor']!=row['cursor']:
            _update_task(conn,task,'queued',live['cursor']);return
        inserted=conn.execute('''INSERT INTO submission_census_pages(id,scope_id,generation,page_key,request_cursor,next_cursor,
           source_total,source_ids,raw_sha256,raw_path,source_url,coverage,unparsed,exhausted,checked_at)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id''',
           (store.identifier(),row['id'],row['generation'],page_key,Jsonb(row['cursor']),Jsonb(found['cursor']),
            total,Jsonb(ids),coverage['raw_sha256'],coverage['raw_path'],coverage['endpoint'],Jsonb(coverage),Jsonb(unparsed),terminal,
            coverage.get('checked_at'))).fetchone()
        conn.execute('''UPDATE submission_census_scopes SET source_total=%s,source_ids=%s,cursor=%s,
             state='enumerating',page_count=page_count+%s,first_checked_at=COALESCE(first_checked_at,%s::timestamptz),
             last_checked_at=%s,reference_index_updated_at=%s::timestamptz,error=NULL,updated_at=now() WHERE id=%s''',
            (total,Jsonb(sorted(expected)),Jsonb(found['cursor']),1 if inserted else 0,coverage.get('checked_at'),coverage.get('checked_at'),previous_index_clock or index_clock,row['id']))
        if total>API_WINDOW or coverage.get('needs_partition'):
            _split(conn,dict(row,source_total=total),task)
        else:
            _update_task(conn,task,'queued',found['cursor'])
    if total>API_WINDOW or coverage.get('needs_partition'):
        return
    if previous_index_clock and index_clock and previous_index_clock!=index_clock:
        return _fail_source(task,row,'source_index_snapshot_changed',{'previous_index_clock':str(previous_index_clock),'new_index_clock':str(index_clock)})
    if inconsistent or len(expected)>total:
        return _fail_source(task,row,'source_total_changed',{'previous_total':row['source_total'],'new_total':total,'unique_ids':len(expected)})
    gaps=store.one('SELECT COALESCE(sum(jsonb_array_length(unparsed)),0) n FROM submission_census_pages WHERE scope_id=%s AND generation=%s',
                  (row['id'],row['generation']))['n']
    if terminal:
        if len(expected)!=total or gaps:
            return _fail_source(task,row,'source_page_chain_incomplete',{'source_total':total,'unique_ids':len(expected),'unparsed_records':gaps})
        with store.connection() as conn:
            conn.execute("UPDATE submission_census_scopes SET source_complete=true,state='source_enumerated',updated_at=now() WHERE id=%s",(row['id'],))
        return reconcile(task,_row(row['id']))
    history.event(task['id'],'historical','submission_census_page','queued',
       {'census_id':row['id'],'source_total':total,'unique_source_ids':len(expected),'page_ids':len(ids),
        'page_start':coverage.get('page_start'),'source_url':coverage['endpoint'],'independent_reference_only':True})


def process_repair(task):
    """A new request after an already recorded gap; no pre-audit injection."""
    payload=task['payload'];reference=_row(payload['census_id'])
    if not reference or not reference['source_complete'] or not payload.get('reference_recorded_before_repair'):
        raise ValueError('Missing complete, committed independent reference before repair')
    if payload['generation']!=reference['generation']:
        history.task_update(task,'completed_with_gaps',error={'code':'reference_generation_superseded'});return
    if len(payload.get('ids',[]))>100 or not set(payload.get('ids',[]))<=set(reference['source_ids']):
        raise ValueError('Repair IDs must belong to the committed source reference and fit its durable batch')
    campaign=store.one('SELECT * FROM historical_campaigns WHERE id=%s',(reference['campaign_id'],))
    asset_id=(campaign or {}).get('config',{}).get('bulk_bootstrap_asset')
    if asset_id:
        scan=store.one("SELECT * FROM bulk_snapshot_scans WHERE snapshot_id=%s ORDER BY completed_at DESC NULLS LAST LIMIT 1",(asset_id,))
        pending=store.one("""SELECT EXISTS(SELECT 1 FROM pipeline_queue WHERE kind='bulk_metadata_page'
             AND payload->>'snapshot_id'=%s AND state<>'completed') pending""",(asset_id,))['pending']
        ready=bool(scan and scan['state']=='completed')
        if scan and scan['state']=='completed_with_gaps':
            from .snapshot_tail import scan_readiness
            asset=store.one('SELECT * FROM bulk_snapshot_assets WHERE id=%s',(asset_id,))
            ready=scan_readiness(campaign,asset,scan)['ready']
        if not ready or pending:
            history.task_update(task,'queued',error={'code':'bulk_bootstrap_in_progress','snapshot_id':asset_id,
                'message':'Keep the recorded source gap; wait for the ongoing official full-file L1 handoff before requesting the same IDs again'},delay=120)
            return
    existing=store.rows('''SELECT c.candidate_key FROM research_candidates c JOIN paper_index_state s ON s.candidate_id=c.id
        WHERE c.candidate_key=ANY(%s) AND s.normalization_status='normalized'
        AND s.submission_date_status IN ('verified_v1_history','verified_submission_history','verified_snapshot_v1_history')
        AND NULLIF(btrim(s.submission_date_evidence->>'source_url'),'') IS NOT NULL AND s.first_submitted_at BETWEEN %s AND %s
        AND c.metadata->'categories' ? %s''',(['arxiv:'+value for value in payload['ids']],reference['start_date'],reference['end_date'],reference['category']))
    satisfied={r['candidate_key'][6:] for r in existing};requested=[value for value in payload['ids'] if value not in satisfied]
    if not requested:
        history.task_update(task,'completed',{'satisfied_by_existing_verified_metadata':sorted(satisfied),'network_requests':0,
            'reference_state_not_changed':True})
        history.event(task['id'],'historical','census_gap_repair_already_satisfied','completed',
            {'census_id':reference['id'],'ids':sorted(satisfied),'reference_comparison_still_required':True})
        return
    found=arxiv_monitor.discover({'provider':'arxiv_api','ids':requested},limit=100)
    returned={c['metadata']['canonical_arxiv_id'] for c in found['candidates']}
    outside=returned-set(requested)
    if outside:raise ValueError('Explicit-ID repair returned unrequested paper identities')
    missing=sorted(set(requested)-returned)
    with store.connection() as conn:
        conn.execute('''INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role)
           VALUES(%s,'backfill','pipeline_managed','census_gap_repair',%s,%s,'pipeline_reference') ON CONFLICT DO NOTHING''',
           (task['id'],Jsonb({'provider':'arxiv_api','ids':requested,'census_id':reference['id']}),Jsonb({'whole_task_item_limit':None})))
        if found['candidates']:
            history.enqueue(conn,'normalization','metadata_page','census-repair:'+task['id']+':'+found['coverage']['raw_sha256'],
               {'job_id':task['id'],'candidates':found['candidates'],'coverage':found['coverage'],
                'reference_gap_recorded_before_fetch':True,'census_id':reference['id']})
        error={'code':'explicit_ids_incomplete','missing_ids':missing,'unparsed':found['coverage'].get('unparsed_entries')} if missing or found['coverage'].get('unparsed_entries') else None
        _update_task(conn,task,'retry_wait' if error else 'completed',error=error,delay=86400 if error else 0)
    history.event(task['id'],'historical','census_gap_repair_fetched','retry_wait' if error else 'completed',
                  {'census_id':reference['id'],'requested_ids':requested,'already_satisfied_ids':sorted(satisfied),'returned_ids':sorted(returned),
                   'missing_ids':missing,'source_evidence':found['coverage'],'analysis_complete':False})


def coverage_summary(campaign_id):
    """Whole scoped reference coverage; partial counts never become a denominator."""
    campaign=store.one('SELECT * FROM historical_campaigns WHERE id=%s',(campaign_id,))
    if not campaign:return {'campaign_id':campaign_id,'verified_complete':False,'source_total':None,'error':'campaign_not_found'}
    categories=[r['category'] for r in store.rows('SELECT DISTINCT category FROM historical_partitions WHERE campaign_id=%s ORDER BY category',(campaign_id,))]
    # Test/custom campaigns may deliberately specify a smaller category set.
    if not categories:
        categories=[r['category'] for r in store.rows('SELECT DISTINCT category FROM submission_census_scopes WHERE campaign_id=%s ORDER BY category',(campaign_id,))]
    bounds=list(history.month_ranges(campaign['target_start'],campaign['target_end']))
    required={(category,start,end) for category in categories for start,end in bounds}
    roots=store.rows('SELECT * FROM submission_census_scopes WHERE campaign_id=%s AND parent_id IS NULL ORDER BY category,start_date',(campaign_id,))
    selected=[r for r in roots if (r['category'],r['start_date'],r['end_date']) in required]
    # Recheck current witnesses even before the periodic invalidator has run.
    # A formerly verified row must not hide a later date conflict or newly known
    # strong-v1 work absent from the independent source reference.
    inspect_rows=[r for r in selected if r['state']=='verified']
    batched,policies=_inspect_reference_batch(inspect_rows) if len(inspect_rows)>32 else ({},{})
    def current_policy(row):
        return policies[row['id']] if row['id'] in policies else _current_date_policy(row)
    stale=[]
    for row in selected:
        if row['state']!='verified':continue
        check=batched[row['id']] if row['id'] in batched else _inspect_reference(row)
        policy_current=current_policy(row)
        if not policy_current or _actual_reference_change(row,check):
            stale.append({'census_id':row['id'],'category':row['category'],'start_date':row['start_date'],'end_date':row['end_date'],
                          'calendar_date_policy_current':policy_current,**check})
    stale_ids={s['census_id'] for s in stale}
    existing={(r['category'],r['start_date'],r['end_date']) for r in selected}
    missing_scopes=[{'category':c,'start_date':a,'end_date':b} for c,a,b in sorted(required-existing)]
    source_ready=bool(required) and not missing_scopes and all(r['source_complete'] and r['source_total'] is not None and
                    len(set(r['source_ids']))==r['source_total'] and current_policy(r) for r in selected)
    descendants=store.rows('SELECT id,parent_id,state,source_total FROM submission_census_scopes WHERE campaign_id=%s AND parent_id IS NOT NULL',(campaign_id,))
    # Old split-tree records are retained. A refreshed parent fitting inside one
    # API window no longer depends on its former children, so those preserved
    # historical rows must not prevent an otherwise complete new generation.
    active_children=[];frontier=[r for r in selected if r['source_total'] is not None and r['source_total']>API_WINDOW]
    while frontier:
        parent=frontier.pop()
        children=[r for r in descendants if r['parent_id']==parent['id']]
        active_children+=children
        frontier.extend(r for r in children if r['source_total'] is not None and r['source_total']>API_WINDOW)
    child_gaps=[];child_policy_pending=False
    for child in active_children:
        child_row=_row(child['id']);policy_current=_current_date_policy(child_row)
        child_enumerated=bool(child_row['source_complete'] and child_row['source_total'] is not None
                              and len(set(child_row['source_ids']))==child_row['source_total'])
        child_policy_pending=child_policy_pending or not policy_current
        source_ready=source_ready and child_enumerated
        if child['state']!='verified' or not policy_current:
            child_gaps.append({**{k:child[k] for k in ('id','parent_id','state')},'calendar_date_policy_current':policy_current})
    source_ready=source_ready and not child_policy_pending
    fully_verified=source_ready and not stale and not child_gaps and all(r['state']=='verified' and r['verified_at'] and not r['missing_ids'] and
                   not r['pending_normalization_ids'] and not r['date_unverified_ids'] and not r['scope_mismatch_ids'] and
                   not r['source_reference_missing_ids'] and not r['post_reference_update_ids'] for r in selected)
    source_ids=set().union(*(set(r['source_ids']) for r in selected)) if selected else set()
    gaps=set().union(*(set(r['missing_ids']) for r in selected)) if selected else set()
    pending=set().union(*(set(r['pending_normalization_ids']) for r in selected)) if selected else set()
    date_pending=set().union(*(set(r['date_unverified_ids']) for r in selected)) if selected else set()
    mismatches=set().union(*(set(r['scope_mismatch_ids']) for r in selected)) if selected else set()
    reference_missing=set().union(*(set(r['source_reference_missing_ids']) for r in selected)) if selected else set()
    post_updates=set().union(*(set(r['post_reference_update_ids']) for r in selected)) if selected else set()
    for check in stale:
        gaps.update(check['missing_ids']);pending.update(check['pending_normalization_ids'])
        date_pending.update(check['date_unverified_ids']);mismatches.update(check['scope_mismatch_ids'])
        reference_missing.update(check['source_reference_missing_ids']);post_updates.update(check['post_reference_update_ids'])
    details=[]
    for row in selected:
        details.append({k:row[k] for k in ('id','category','start_date','end_date','state','generation','source_complete',
                  'source_total','page_count','first_checked_at','last_checked_at','verified_at','error')})
        details[-1].update(source_unique_ids=len(set(row['source_ids'])),missing_count=len(row['missing_ids']),
             pending_normalization_count=len(row['pending_normalization_ids']),date_unverified_count=len(row['date_unverified_ids']),
             scope_mismatch_count=len(row['scope_mismatch_ids']))
        details[-1].update(source_reference_missing_count=len(row['source_reference_missing_ids']),post_reference_update_count=len(row['post_reference_update_ids']),
             stale_verification=row['id'] in stale_ids,reference_index_updated_at=row['reference_index_updated_at'],last_reconciled_at=row['last_reconciled_at'])
    return {'campaign_id':campaign_id,'target_start':campaign['target_start'],'target_end':campaign['target_end'],
      'monthly_scopes_expected':len(required),'monthly_scopes_created':len(selected),
      'monthly_scopes_verified':sum(r['state']=='verified' and r['id'] not in stale_ids for r in selected),'missing_reference_scopes':missing_scopes,
      'source_enumeration_complete':source_ready,'verified_complete':fully_verified,
      'source_total':len(source_ids) if source_ready else None,
      'source_reference_unique_total':len(source_ids) if source_ready else None,
      'observed_reference_unique_ids':len(source_ids),
      'denominator_basis':'Distinct source IDs from all frozen official category/submission-month API queries; cross-category overlap removed. This is an API reference population, never a local database count.',
      'missing_count':len(gaps),'missing_ids_sample':sorted(gaps)[:1000],
      'pending_normalization_count':len(pending),'date_unverified_count':len(date_pending),
      'scope_mismatch_count':len(mismatches),'scope_mismatch_ids_sample':sorted(mismatches)[:1000],
      'source_reference_missing_count':len(reference_missing),'source_reference_missing_ids_sample':sorted(reference_missing)[:1000],
      'post_reference_update_count':len(post_updates),'post_reference_update_ids_sample':sorted(post_updates)[:1000],
      'stale_verified_scopes':stale,'unverified_child_scopes':child_gaps,
      'last_source_check_at':max((r['last_checked_at'] for r in selected if r['last_checked_at']),default=None),
      'scopes':details,
      'boundary':'Scoped, dated metadata verification only. Requires official v1 submission-history evidence separately; does not establish full-text analysis, all-company completeness or independent experimental reproduction.'}
