"""L1 normalization and evidence labels; no relevance deletion or abstract-as-fulltext."""
import json
from datetime import date, datetime, timezone
from contextlib import nullcontext
from psycopg import DataError

from psycopg.types.json import Jsonb
from . import history, monitor_store as ms, store, taxonomy, submission_dates


def iso_date(value):
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def iso_datetime(value):
    try:
        parsed=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (ValueError,TypeError):
        return None


def priority(classification):
    families={label['path'][0] for label in classification['labels']}
    weights={'self_evolution':50,'agents':40,'infrastructure':35,'infra':35,'training':30,
             'models':25,'robotics':25,'science':25,'safety':20,'self_improvement':50}
    return (30 if classification['relevance']=='core_in_scope' else 10 if classification['relevance']=='matched_ai' else 0)+max([weights.get(f,20) for f in families] or [0])


def save_classification(candidate_id,version_id,candidate,page_id=None,connection=None):
    result=taxonomy.classify(candidate)
    meta=candidate.get('metadata',{})
    arxiv_record=bool(meta.get('arxiv_id') or meta.get('canonical_arxiv_id') or 'arxiv.org/abs/' in candidate.get('url',''))
    first=iso_date(meta.get('first_submitted_at') or meta.get('first_submission_date') or (meta.get('created') if arxiv_record else None))
    published=iso_date(meta.get('publication_date'))
    precision=meta.get('publication_date_precision') or meta.get('date_precision') or ('day' if published else None)
    index_date=first or (published if precision=='day' and not arxiv_record else None)
    latest=iso_datetime(meta.get('latest_version_at') or meta.get('version_at') or meta.get('updated'))
    membership='in_target' if index_date and history.START<=str(index_date)<=history.END else 'out_of_target' if index_date else 'unknown_date'
    score=priority(result)
    with (nullcontext(connection) if connection is not None else store.connection()) as conn:
        previous=conn.execute('SELECT * FROM paper_index_state WHERE candidate_id=%s FOR UPDATE',(candidate_id,)).fetchone()
        preserve_publication=bool(not arxiv_record and previous and not meta.get('publication_date')
          and previous.get('submission_date_status') in ('verified_official_publication','verified_official_publication_interval','date_conflict_needs_review'))
        publication_meta=meta;pmlr_date=None
        if not arxiv_record and meta.get('metadata_source')=='pmlr':
            from .pmlr_date_validation import normalization_decision
            receipt=conn.execute('SELECT id,metadata_hash,version_label FROM candidate_versions WHERE id=%s AND candidate_id=%s',
                                 (version_id,candidate_id)).fetchone() or {}
            pmlr_date=normalization_decision(candidate,receipt,previous)
            publication_meta=pmlr_date['effective_metadata']
            if pmlr_date['preserve_previous_date'] and previous:
                published=previous.get('publication_date');precision=previous.get('date_precision')
        snapshot_receipt=conn.execute('SELECT * FROM bulk_snapshot_assets WHERE id=%s',(meta['snapshot_asset_id'],)).fetchone() if meta.get('snapshot_asset_id') else None
        resolved=submission_dates.resolve(meta,previous,snapshot_receipt) if arxiv_record else None
        if resolved:first=resolved['first']
        clear_created_date=bool(resolved and resolved['status']=='unverified_source_created_date')
        indexed=conn.execute('''INSERT INTO paper_index_state(candidate_id,first_submitted_at,latest_version_at,target_membership,
            relevance,normalization_status,source_page_id,policy_version,priority_score)
            VALUES(%s,%s,%s,%s,%s,'normalized',%s,%s,%s) ON CONFLICT(candidate_id) DO UPDATE SET
            first_submitted_at=COALESCE(excluded.first_submitted_at,paper_index_state.first_submitted_at),
            latest_version_at=GREATEST(paper_index_state.latest_version_at,excluded.latest_version_at),
            target_membership=CASE WHEN excluded.first_submitted_at IS NULL THEN paper_index_state.target_membership ELSE excluded.target_membership END,
            relevance=excluded.relevance,normalization_status='normalized',last_synced_at=now(),
            policy_version=excluded.policy_version,priority_score=excluded.priority_score RETURNING *''',
            (candidate_id,first,latest,membership,result['relevance'],page_id,result['rule_version'],score)).fetchone()
        # Sparse source updates must not erase a previously evidenced exact date.
        if clear_created_date:
            # Sparse updates elsewhere keep their old dates, but COALESCE must
            # not revive the weak structured-created date just invalidated.
            if indexed['first_submitted_at'] is not None:
                conn.execute('UPDATE paper_index_state SET first_submitted_at=NULL WHERE candidate_id=%s',(candidate_id,))
            first=None
        else:
            first=indexed['first_submitted_at']
        if not meta.get('publication_date') or (precision!='day' and indexed['date_precision']=='day' and indexed['publication_date']):
            published=indexed['publication_date']
            precision=indexed['date_precision']
        if clear_created_date:precision=None
        index_date=first or (None if arxiv_record else published if precision=='day' else indexed['index_date'])
        membership='in_target' if index_date and history.START<=str(index_date)<=history.END else 'out_of_target' if index_date else 'unknown_date'
        conn.execute('''UPDATE paper_index_state SET publication_date=%s,index_date=%s,date_basis=%s,date_precision=%s
            ,target_membership=%s WHERE candidate_id=%s''',(published,index_date,'arxiv_first_submission' if first else 'official_publication_date' if index_date else 'unknown_or_coarse',
                                    'day' if first else precision,membership,candidate_id))
        conn.execute('''UPDATE paper_index_state SET last_source_check_at=GREATEST(last_source_check_at,%s::timestamptz),normalized_at=now()
                        WHERE candidate_id=%s''',(iso_datetime(meta.get('last_synced_at') or meta.get('fetched_at')),candidate_id))
        lower,upper,public_precision=submission_dates.publication_bounds(publication_meta) if not arxiv_record else (index_date,index_date,None if clear_created_date else 'day')
        if not arxiv_record and lower is None and previous:
            lower,upper=previous.get('date_lower_bound'),previous.get('date_upper_bound')
            public_precision=previous.get('date_precision')
        if not arxiv_record and previous and previous.get('date_precision')=='day' and previous.get('publication_date') and public_precision!='day':
            lower=upper=previous['publication_date'];public_precision='day'
        if lower and upper:
            membership='in_target' if str(lower)>=history.START and str(upper)<=history.END else 'out_of_target' if str(upper)<history.START or str(lower)>history.END else 'unknown_date'
        conn.execute('''UPDATE paper_index_state SET submission_date_status=%s,submission_date_evidence=%s,
          target_membership=%s,date_basis=CASE WHEN %s THEN %s ELSE date_basis END,
          date_precision=COALESCE(%s,date_precision),date_lower_bound=%s,date_upper_bound=%s WHERE candidate_id=%s''',
          (resolved['status'] if resolved else pmlr_date['status'] if pmlr_date else previous['submission_date_status'] if preserve_publication else 'verified_official_publication' if public_precision=='day' and lower else 'verified_official_publication_interval' if lower else 'unknown_date',
           Jsonb(resolved['evidence'] if resolved else pmlr_date['evidence'] if pmlr_date else previous['submission_date_evidence'] if preserve_publication else {'source_url':candidate['url'],'basis':'official_publication_date','precision':public_precision,'source_evidence':meta.get('publication_date_evidence')}),
           membership,bool(not arxiv_record and lower and public_precision in ('month','year')),
           'official_publication_'+str(public_precision)+'_interval',public_precision,lower,upper,candidate_id))
        for label in result['labels']:
            conn.execute('''INSERT INTO paper_topics(candidate_id,version_id,topic_id,topic_path,label,basis,status,rule_version)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                (candidate_id,version_id,label['id'],Jsonb(label['path']),label['label'],Jsonb(label['basis']),label['status'],result['rule_version']))
        if candidate.get('kind','paper')=='paper' and score>=60 and result['relevance'] in ('core_in_scope','matched_ai') and index_date and str(index_date)>=history.START and index_date<=date.today():
            from .fulltext_runtime import content_identity
            history.enqueue(conn,'fulltext','acquire_candidate',content_identity(candidate_id,meta,version_id),
                {'candidate_id':candidate_id,'metadata_version_id':version_id,'url':candidate['url'],
                 'priority_score':score,'selection_basis':result['labels'],'include_robotics':True,
                 'rule_boundary':'Processing priority only; not a claim of quality or removal of L1 data'})
    return result


def process(task):
    payload=task['payload'];cursor=dict(task['cursor']);offset=int(cursor.get('offset',0))
    if task['kind']=='parse_quarantine':
        history.task_update(task,'needs_review',cursor,{'code':'source_records_unparsed','count':len(payload['records']),
                  'message':'Raw records retained; parser repair is required, not falsely normalized'})
        return
    candidates=payload['candidates'];batch=candidates[offset:offset+50]
    partition_id=payload.get('partition_id')
    if partition_id:
        job=store.job(partition_id)
    else:
        job=store.job(payload['job_id'])
    try:
        saved=ms.save_page(job,{'candidates':batch,'coverage':payload.get('coverage',{})})
    except Exception as exc:
        if not isinstance(exc,(ValueError,TypeError,KeyError,DataError)):raise
        # Isolate a bad field/record, while other valid records continue.
        saved=[]
        for candidate in batch:
            try:
                saved+=ms.save_page(job,{'candidates':[candidate],'coverage':payload.get('coverage',{})})
            except Exception as error:
                if not isinstance(error,(ValueError,TypeError,KeyError,DataError)):raise
                with store.connection() as conn:
                    history.enqueue(conn,'normalization','parse_quarantine','bad-record:'+ms.digest(candidate),
                        {'records':[{'candidate':candidate,'error':str(error)[:400]}],'page_id':payload.get('page_id')})
    with store.connection() as conn:
        for item in sorted(saved,key=lambda item:item['candidate_id']):
            save_classification(item['candidate_id'],item['version_id'],item['candidate'],payload.get('page_id'),connection=conn)
    offset+=len(batch);cursor['offset']=offset
    history.task_update(task,'completed' if offset>=len(candidates) else 'queued',cursor)
    if offset>=len(candidates) and payload.get('recovery_of'):
        store.one("UPDATE pipeline_queue SET state='recovered',completed_at=now() WHERE id=%s RETURNING id",(payload['recovery_of'],))
    history.event(task['id'],'normalization','metadata_normalized','completed' if offset>=len(candidates) else 'queued',
                  {'offset':offset,'page_candidates':len(candidates),'stored_in_batch':len(saved),'all_candidates_kept_before_priority':True})


def seed_existing():
    """Classify old index without overwriting any old metadata or source history."""
    rows=store.rows("SELECT c.*,v.id AS version_id FROM research_candidates c JOIN candidate_versions v ON v.id=c.current_metadata_version WHERE c.kind='paper'")
    job=store.create_job('backfill',{'provider':'local_normalization','no_network':True},
                         {'whole_task_item_limit':None,'batch_size':50})
    store.one("UPDATE research_jobs SET status='pipeline_managed',processing_role='normalization' WHERE id=%s RETURNING id",(job['id'],))
    count=0
    with store.connection() as conn:
        for offset in range(0,len(rows),100):
            candidates=[{'url':row['canonical_url'],'kind':'paper','title':row['title'],'metadata':row['metadata']} for row in rows[offset:offset+100]]
            history.enqueue(conn,'normalization','metadata_page','existing-normalization:'+str(offset)+':'+ms.digest([row['id'] for row in rows[offset:offset+100]]),
                {'job_id':job['id'],'candidates':candidates,'coverage':{'boundary':'Already indexed actual metadata; no new network freshness claim'}})
            count+=1
    return {'job_id':job['id'],'papers':len(rows),'batches':count}
