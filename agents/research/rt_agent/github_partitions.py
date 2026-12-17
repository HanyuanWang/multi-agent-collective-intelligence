"""Durable daily GitHub search partitions, not an artificial 1,000-result cap.

Uses the existing PyGithub connector and shared safe transport. A partition is
complete only if its own query exhausts and every descendant partition verifies.
Single-day saturation remains an explicit gap, never an invented hourly query.
"""
import copy
import re
from datetime import date,datetime,timedelta,timezone
from email.utils import parsedate_to_datetime

from psycopg.types.json import Jsonb
from . import github_monitor,history,monitor_store as ms,store

DOCS='https://docs.github.com/en/search-github/searching-on-github/searching-for-repositories'
TERMINAL_BAD={'needs_review','failed','dead_letter','cancelled','cancelled_with_gaps','completed_with_gaps'}


def _bounds(scope,cp):
    frozen=cp.get('github_partition_scope')
    if frozen:
        return frozen
    today=datetime.now(timezone.utc).date()
    explicit=bool(scope.get('start_date') or scope.get('end_date'))
    if explicit:
        start=date.fromisoformat(str(scope.get('start_date','2008-01-01'))[:10])
        end=date.fromisoformat(str(scope.get('end_date',today.isoformat()))[:10])
        basis='explicit_original_scope_dates'
        confirmed=True
    else:
        days=max(1,int(scope.get('discovery_days',3)))
        end=today
        start=today-timedelta(days=days)
        # schedule_due freezes this qualifier when the monitor job is created.
        # Retrying several days later must not silently drop its oldest day.
        field='pushed' if scope.get('date_field')=='pushed' else 'created'
        lower=re.search(r'(?:^|\s)'+field+r':>=(\d{4}-\d{2}-\d{2})(?:\s|$)',str(scope.get('query','')))
        if lower:
            start=date.fromisoformat(lower[1])
        basis='configured_incremental_window' if 'discovery_days' in scope else 'default_three_day_window_not_full_original_query'
        confirmed='discovery_days' in scope
    if start>end:
        raise ValueError('Search date window is reversed')
    frozen={'start_date':start.isoformat(),'end_date':end.isoformat(),
            'date_field':'pushed' if scope.get('date_field')=='pushed' else 'created',
            'basis':basis,'scope_confirmed':confirmed,'date_timezone':'UTC',
            'minimum_granularity':'day','documentation_url':DOCS}
    cp['github_partition_scope']=frozen
    return frozen


def _enqueue(conn,root_job_id,scope,start,end,proof,parent_task_id=None,terminal_review=None):
    child_scope=copy.deepcopy(scope)
    child_scope.update(provider='github_search',start_date=start,end_date=end,date_field=proof['date_field'])
    key='github-search-partition:'+ms.digest([root_job_id,child_scope.get('query'),start,end,proof['date_field']])
    payload={'root_job_id':root_job_id,'parent_task_id':parent_task_id,'scope':child_scope,
             'original_scope':proof['original_scope'],'partition_proof':proof,
             'start_date':start,'end_date':end,'scope_confirmed':proof['scope_confirmed']}
    if terminal_review:
        payload['terminal_review']=terminal_review
    return history.enqueue(conn,'github','github_search_partition',key,payload)


def split_search(job,cp,found):
    """Persist immediate descendants and mutate the caller's durable checkpoint.

    The caller must already save the returned parent page as metadata. Repeated
    split requests are idempotent. A default narrowed window is never treated as
    proof that an originally unbounded search completed.
    """
    if cp.get('github_partition_children'):
        return list(cp['github_partition_children'])
    scope=copy.deepcopy(job['scope'])
    bounds=_bounds(scope,cp)
    start=date.fromisoformat(bounds['start_date'])
    end=date.fromisoformat(bounds['end_date'])
    proof=dict(bounds,original_scope=copy.deepcopy(scope),
               source_coverage=copy.deepcopy(found.get('coverage',{})),
               reason='upstream_search_window_or_incomplete_results',
               whole_github_exhaustive=False)
    with store.connection() as conn:
        if start==end:
            children=[_enqueue(conn,job['id'],scope,start.isoformat(),end.isoformat(),proof,
                               terminal_review='single_day_search_window_unverifiable')]
        else:
            middle=start+timedelta(days=(end-start).days//2)
            children=[_enqueue(conn,job['id'],scope,start.isoformat(),middle.isoformat(),proof),
                      _enqueue(conn,job['id'],scope,(middle+timedelta(days=1)).isoformat(),end.isoformat(),proof)]
    cp['github_partition_children']=children
    cp['github_partition_coverage']={'status':'waiting_children','original_bounds':bounds,
          'parent_window_complete':False,'children':children}
    history.event(job['id'],'github','search_partitioned','waiting_children',
                  {'children':children,'bounds':bounds,'source_coverage':found.get('coverage',{})})
    return children


def _reference_job(task):
    scope=task['payload']['scope']
    store.one('''INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role,started_at)
        VALUES(%s,'backfill','pipeline_managed','github_search_partition',%s,%s,'pipeline_reference',now())
        ON CONFLICT(id) DO NOTHING RETURNING id''',
        (task['id'],Jsonb(scope),Jsonb({'max_items':100,'max_seconds':120})))
    return store.job(task['id'])


def _update(task,state,cp,error=None,delay=0):
    history.task_update(task,state,cursor=cp,error=error,delay=delay)
    reference_state=state if state in ('completed','needs_review') else 'pipeline_managed'
    store.one('''UPDATE research_jobs SET status=%s,stage=%s,checkpoint=%s,error=%s,heartbeat=now(),
                  updated_at=now(),next_run_at=now()+(%s*interval '1 second'),
                  last_success_at=CASE WHEN %s='completed' THEN now() ELSE last_success_at END
                  WHERE id=%s RETURNING id''',
              (reference_state,'done' if state=='completed' else 'github_search_partition',Jsonb(cp),
               Jsonb(error) if error else None,delay,state,task['id']))


def _review(task,cp,code,details=None):
    error={'code':code,'message':'Search coverage cannot be verified; saved metadata is retained',
           'details':details or {}}
    _update(task,'needs_review',cp,error)
    history.event(task['id'],'github','partition_gap','needs_review',error)


def _status(task_id,path):
    if task_id in path:
        return 'needs_review'
    task=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task_id,))
    if not task or task['kind']!='github_search_partition':
        return 'needs_review'
    if task['state'] in TERMINAL_BAD:
        return 'needs_review'
    if task['state']=='completed':
        return 'completed' if task['payload'].get('scope_confirmed',False) else 'needs_review'
    cp=task['cursor'] or {}
    children=cp.get('children') or []
    if task['state']=='waiting_children' and children:
        statuses=[_status(child,path|{task_id}) for child in children]
        if 'needs_review' in statuses:
            _review(task,cp,'descendant_partition_unverifiable',{'child_states':statuses,'children':children})
            return 'needs_review'
        if all(status=='completed' for status in statuses):
            if not task['payload'].get('scope_confirmed',False):
                _review(task,cp,'default_window_does_not_verify_unbounded_original_scope')
                return 'needs_review'
            _update(task,'completed',cp)
            history.event(task_id,'github','children_complete','completed',{'children':children})
            return 'completed'
    return 'pending'


def parent_status(childids):
    """Return completed/pending/needs_review, checking nested children postorder."""
    if not childids:
        return 'needs_review'
    statuses=[_status(task_id,set()) for task_id in childids]
    return 'needs_review' if 'needs_review' in statuses else 'completed' if all(value=='completed' for value in statuses) else 'pending'


def _retry_after(exc):
    value=getattr(exc,'retry_after',None)
    try:
        return max(0,int(float(value)))
    except (ValueError,TypeError):
        try:
            moment=parsedate_to_datetime(str(value))
            if not moment.tzinfo:
                moment=moment.replace(tzinfo=timezone.utc)
            return max(0,int((moment-datetime.now(timezone.utc)).total_seconds())+1)
        except (ValueError,TypeError,OverflowError):
            return 0


def process(task):
    """Read/persist one real API page, then return control to the durable queue."""
    cp=copy.deepcopy(task.get('cursor') or {})
    try:
        job=_reference_job(task)
        if task['payload'].get('terminal_review'):
            _review(task,cp,task['payload']['terminal_review'],task['payload'].get('partition_proof'))
            return
        if cp.get('children'):
            status=parent_status(cp['children'])
            if status=='completed' and task['payload'].get('scope_confirmed',False):
                _update(task,'completed',cp)
            elif status=='needs_review':
                _review(task,cp,'descendant_partition_unverifiable')
            else:
                _update(task,'waiting_children',cp)
            return
        scope=task['payload']['scope']
        previous_cursor=copy.deepcopy(cp.get('search_cursor') or {})
        found=github_monitor.discover_search(scope,previous_cursor,limit=100)
        # This transaction completes before any split/priority decision.
        saved=ms.save_page(job,found)
        cp['search_cursor']=found.get('cursor',previous_cursor)
        cp['pages']=cp.get('pages',0)+1
        cp['metadata_seen']=cp.get('metadata_seen',0)+len(saved)
        cp['coverage']=found.get('coverage',{})
        history.event(task['id'],'github','partition_page_saved','saved',
                      {'records':len(saved),'cursor':cp['search_cursor'],'coverage':cp['coverage']})
        incomplete=bool(cp['coverage'].get('needs_partition') or cp['coverage'].get('incomplete_results')
                        or int(cp['coverage'].get('total_reported',0) or 0)>1000)
        if incomplete:
            start=date.fromisoformat(task['payload']['start_date'])
            end=date.fromisoformat(task['payload']['end_date'])
            if start==end:
                _review(task,cp,'single_day_search_window_unverifiable',cp['coverage'])
                return
            middle=start+timedelta(days=(end-start).days//2)
            proof=dict(task['payload']['partition_proof'],parent_task_id=task['id'],source_coverage=cp['coverage'])
            with store.connection() as conn:
                cp['children']=[_enqueue(conn,task['payload']['root_job_id'],scope,start.isoformat(),middle.isoformat(),proof,task['id']),
                  _enqueue(conn,task['payload']['root_job_id'],scope,(middle+timedelta(days=1)).isoformat(),end.isoformat(),proof,task['id'])]
            _update(task,'waiting_children',cp)
            history.event(task['id'],'github','partition_split','waiting_children',{'children':cp['children'],'source_coverage':cp['coverage']})
            return
        if found.get('exhausted'):
            if not task['payload'].get('scope_confirmed',False):
                _review(task,cp,'default_window_does_not_verify_unbounded_original_scope')
            else:
                _update(task,'completed',cp)
                history.event(task['id'],'github','partition_exhausted','completed',{'pages':cp['pages'],'metadata_seen':cp['metadata_seen'],'coverage':cp['coverage']})
            return
        if cp['search_cursor']==previous_cursor:
            _review(task,cp,'nonadvancing_search_cursor',cp['coverage'])
            return
        _update(task,'queued',cp)
    except Exception as exc:
        row=store.one('UPDATE pipeline_queue SET retry_count=retry_count+1 WHERE id=%s RETURNING retry_count',(task['id'],))
        retry=row['retry_count'] if row else task.get('retry_count',0)+1
        error={'code':getattr(exc,'code',type(exc).__name__),'attempt':retry,'message':str(exc)[:500]}
        delay=max(min(86400,30*2**min(retry,10)),_retry_after(exc))
        _update(task,'retry_wait',cp,error,delay)
        history.event(task['id'],'github','partition_fetch_failed','retry_wait',dict(error,retry_seconds=delay))
