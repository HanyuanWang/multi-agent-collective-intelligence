# Atomic, append-only dead-link observations; no original page body is invented.
import json
from psycopg.types.json import Jsonb
from . import monitor_store as ms,store


def commit(task,source,inventory,cursor,original_url,url,remaining,error):
    if error.code not in ('http_404','http_410'):raise ValueError('Only explicit permanent HTTP link failures are eligible')
    observed=store.timestamp();failure_id=store.identifier()
    details={'code':error.code,'message':str(error),'retry_after':error.retry_after,'checked_at':observed}
    next_cursor=dict(cursor,frontier=remaining,visited=list(dict.fromkeys(list(cursor.get('visited') or [])+[url])),
      failure_ids=list(cursor.get('failure_ids') or [])+[failure_id])
    next_cursor['failed_source_urls']=list(cursor.get('failed_source_urls') or [])+[{'url':original_url,'encoded_url':url,'failure_id':failure_id,**details}]
    state='enumerating_with_source_gaps' if remaining else 'source_reference_incomplete'
    queue_state='queued' if remaining else 'needs_review'
    key=ms.digest([cursor,url,error.code])
    evidence={'kind':'explicit_HTTP_transport_failure','original_source_root':source['original_url'],
      'requested_url':url,'checked_at':observed,'HTTP_status':int(error.code.removeprefix('http_')),
      'response_body_retained':False,'raw_sha256':None,'raw_path':None,
      'evidence_boundary':'Original transport error and queue snapshot retained; no page body, empty source set, or whole-organization completeness inferred'}
    with store.connection() as conn:
        live=conn.execute('SELECT * FROM source_history_inventories WHERE id=%s FOR UPDATE',(inventory['id'],)).fetchone()
        queue=conn.execute('SELECT * FROM pipeline_queue WHERE id=%s FOR UPDATE',(task['id'],)).fetchone()
        if queue['state'] in ('paused','cancelled','canceled'):return
        if queue['cursor']!=cursor or live['generation']!=inventory['generation']:
            raise ValueError('Concurrent source cursor/generation changed; failed link must not advance it')
        snapshot=json.loads(json.dumps(queue,default=str))
        conn.execute('''INSERT INTO source_history_failures(id,inventory_id,generation,task_id,source_id,page_key,
          original_requested_url,source_url,error,request_cursor,next_cursor,prior_queue_snapshot,evidence)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
          (failure_id,inventory['id'],inventory['generation'],task['id'],source['source_id'],key,original_url,url,
           Jsonb(details),Jsonb(cursor),Jsonb(next_cursor),Jsonb(snapshot),Jsonb(evidence)))
        proof={'failure_id':failure_id,'kind':'transport_failure','source_url':url,'error':details,
          'checked_at':observed,'response_body_retained':False}
        conn.execute('''UPDATE source_history_inventories SET state=%s,parse_failures=parse_failures+1,
          pagination_complete=false,completed_at=NULL,source_evidence=%s,updated_at=now() WHERE id=%s''',
          (state,Jsonb(list(live['source_evidence'])+[proof]),inventory['id']))
        conn.execute('''UPDATE pipeline_queue SET state=%s,cursor=%s,error=%s,claimed_by=NULL,next_run_at=now(),completed_at=NULL WHERE id=%s''',
          (queue_state,Jsonb(next_cursor),Jsonb(details),task['id']))
        conn.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'historical','source_dead_link_retained_and_frontier_advanced',%s,%s)",
          (task['id'],state,Jsonb(dict(proof,remaining_frontier=len(remaining),no_successful_source_page_created=True))))
    return {'state':state,'task_state':queue_state,'failure_id':failure_id,'pagination_complete':False,'source_total':None,'remaining_frontier':len(remaining)}
