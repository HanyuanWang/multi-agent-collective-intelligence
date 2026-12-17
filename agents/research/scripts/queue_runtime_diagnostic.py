"""Two bounded, read-only queue observations; never evaluate or alter coverage."""
import hashlib,json,os,re,sys,time,uuid
from datetime import datetime,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT),str(ROOT/'scripts')]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import arxiv_monitor,store
from coverage_checkpoint import redact,file_tail


def observe(priority_scope_ids):
    result={};errors=[]
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='5s'")
        def query(name,sql,args=(),one=False):
            started=time.perf_counter()
            try:
                with conn.transaction():
                    rows=conn.execute(sql,args)
                    value=rows.fetchone() if one else rows.fetchall()
                result[name]=value
            except Exception as exc:
                errors.append({'section':name,'error_type':type(exc).__name__,'message':str(exc)[:350]})
                result[name]=None
            result.setdefault('query_seconds',{})[name]=round(time.perf_counter()-started,4)
            return result[name]
        query('snapshot',"SELECT now() observed_at,current_setting('transaction_read_only') read_only,pg_current_snapshot()::text snapshot",one=True)
        campaign=query('campaign',"SELECT id,target_start,target_end FROM historical_campaigns WHERE target_start='2024-11-03' AND target_end='2026-11-02' ORDER BY created_at DESC LIMIT 1",one=True)
        cid=campaign['id']
        query('role_runtime','SELECT id,pid,heartbeat,extract(epoch FROM now()-heartbeat) heartbeat_age_seconds,details FROM service_runtime ORDER BY id')
        query('role_kind_states',"""SELECT role,kind,state,count(*) tasks,
          count(*) FILTER(WHERE next_run_at<=now()) due_tasks,min(next_run_at) earliest_due,
          max(heartbeat) newest_heartbeat,max(completed_at) last_completed_at,
          max(error->>'code') example_error_code FROM pipeline_queue
          WHERE role IN ('linking','historical') GROUP BY role,kind,state ORDER BY role,kind,state""")
        query('running_tasks',"""SELECT id,role,kind,state,claimed_by,heartbeat,
          extract(epoch FROM now()-heartbeat) heartbeat_age_seconds,retry_count,next_run_at,created_at,
          error,cursor,payload->>'priority' priority,payload->>'campaign_id' campaign_id,
          payload->>'census_id' census_id,payload->>'audit_id' audit_id
          FROM pipeline_queue WHERE role IN ('linking','historical') AND state='running' ORDER BY role,heartbeat""")
        query('linking_due_next',"""SELECT id,kind,state,next_run_at,heartbeat,retry_count,error,
          payload->>'priority' priority,payload->>'audit_id' audit_id
          FROM pipeline_queue WHERE role='linking'
          AND state IN ('queued','retry_wait','budget_wait','waiting_children') AND next_run_at<=now()
          ORDER BY CASE WHEN payload->>'force'='true' THEN 0
            WHEN payload->>'priority' IN ('user_requested','bulk_bootstrap') THEN 1 ELSE 2 END,
          next_run_at,created_at LIMIT 15""")
        query('priority_gap_scopes',"""SELECT s.id,s.category,s.start_date,s.end_date,s.generation,s.state,
          s.source_complete,s.source_total,jsonb_array_length(s.source_ids) source_id_count,s.page_count,
          s.last_checked_at,s.last_reconciled_at,s.verified_at,s.updated_at,s.error,
          jsonb_array_length(s.source_reference_missing_ids) source_reference_missing_count,
          jsonb_array_length(s.post_reference_update_ids) post_reference_update_count,
          q.id task_id,q.state task_state,q.claimed_by,q.heartbeat,q.next_run_at,q.retry_count,
          q.payload->>'priority' priority,q.error task_error,q.cursor
          FROM submission_census_scopes s LEFT JOIN pipeline_queue q
          ON q.identity_key='submission-census:'||s.id
          WHERE s.id=ANY(%s) ORDER BY s.category,s.start_date""",(priority_scope_ids,))
        query('census_current_policy',"""WITH pages AS (
          SELECT p.scope_id,count(*) total,count(*) FILTER(WHERE p.coverage->>'calendar_date_policy'=%s) current,
            max(p.created_at) latest_page_at FROM submission_census_pages p
          JOIN submission_census_scopes s ON s.id=p.scope_id AND s.generation=p.generation
          WHERE s.campaign_id=%s GROUP BY p.scope_id)
          SELECT s.state,(p.total=p.current) current_date_policy,count(*) scopes,
            count(*) FILTER(WHERE s.source_complete) paginated_complete,
            sum(s.page_count) page_counter,max(p.latest_page_at) latest_page_at,max(s.verified_at) last_verified_at
          FROM submission_census_scopes s LEFT JOIN pages p ON p.scope_id=s.id
          WHERE s.campaign_id=%s AND s.parent_id IS NULL GROUP BY s.state,(p.total=p.current)
          ORDER BY s.state,current_date_policy""",(arxiv_monitor.DATE_SCOPE_POLICY,cid,cid))
        query('census_page_progress',"""SELECT count(*) pages,max(p.created_at) last_page_at,
          count(DISTINCT p.scope_id) scopes_with_pages,max(p.checked_at) last_source_checked_at
          FROM submission_census_pages p JOIN submission_census_scopes s ON s.id=p.scope_id
          WHERE s.campaign_id=%s AND p.coverage->>'calendar_date_policy'=%s""",(cid,arxiv_monitor.DATE_SCOPE_POLICY),True)
        query('audit_states',"""SELECT a.state,a.source_evidence->-1->'coverage'->>'calendar_date_policy' latest_policy,
          q.state task_state,count(*) audits,min(q.next_run_at) earliest_due,max(a.checked_at) latest_checked_at,
          max(q.heartbeat) newest_task_heartbeat,max(q.error->>'code') example_error_code
          FROM coverage_audits a LEFT JOIN pipeline_queue q ON q.identity_key='audit:'||a.id
          WHERE a.campaign_id=%s GROUP BY a.state,a.source_evidence->-1->'coverage'->>'calendar_date_policy',q.state
          ORDER BY a.state,q.state""",(cid,))
        query('recent_events',"""SELECT id,task_id,role,stage,state,created_at,
          jsonb_build_object('code',details->'code','message',details->'message',
            'census_id',details->'census_id','audit_id',details->'audit_id',
            'source_total',details->'source_total','source_unique_ids',details->'source_unique_ids',
            'report_id',details->'report_id','passed',details->'passed',
            'missing_count',CASE WHEN jsonb_typeof(details->'missing_ids')='array' THEN jsonb_array_length(details->'missing_ids') END) details
          FROM pipeline_events WHERE role IN ('linking','historical') ORDER BY id DESC LIMIT 45""")
        query('active_database_work',"""SELECT pid,application_name,state,wait_event_type,wait_event,
          backend_type,query_start,xact_start,extract(epoch FROM now()-query_start) query_age_seconds,
          extract(epoch FROM now()-xact_start) transaction_age_seconds,pg_blocking_pids(pid) blocked_by,
          md5(query) query_md5,length(query) query_characters,
          CASE WHEN query ILIKE '%%submission_census_pages%%' THEN 'census page/policy lookup'
            WHEN query ILIKE '%%submission_census_scopes%%' THEN 'census reference scope work'
            WHEN query ILIKE '%%candidate_key=ANY%%' THEN 'explicit candidate-ID lookup'
            WHEN query ILIKE '%%first_submitted_at BETWEEN%%' THEN 'full monthly strongly-dated category universe'
            WHEN query ILIKE '%%paper_identity%%' THEN 'paper identity work'
            WHEN query ILIKE '%%coverage_audit%%' THEN 'stratified audit work'
            WHEN query ILIKE '%%pipeline_queue%%' THEN 'pipeline queue work'
            ELSE 'other' END query_family,
          left(regexp_replace(regexp_replace(query,'''[^'']*''','?', 'g'),'[[:space:]]+',' ','g'),320) sanitized_query_prefix
          FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()
          AND state<>'idle' AND application_name NOT LIKE '%%:synthetic'
          ORDER BY query_start NULLS LAST LIMIT 20""")
        query('recent_acceptance_reports',"""SELECT id,state,created_at,artifact_status,report_sha256,
          report->>'checked_at' report_checked_at,report->'levels'->'arxiv_metadata'->>'passed' arxiv_metadata_passed
          FROM coverage_acceptance_reports WHERE campaign_id=%s ORDER BY created_at DESC LIMIT 3""",(cid,))
        query('claim_linking_plan',"""EXPLAIN (FORMAT JSON) SELECT id FROM pipeline_queue
          WHERE role='linking' AND state IN ('queued','retry_wait','budget_wait','waiting_children')
          AND next_run_at<=now() ORDER BY CASE WHEN payload->>'force'='true' THEN 0
            WHEN payload->>'priority' IN ('user_requested','bulk_bootstrap') THEN 1 ELSE 2 END,
          next_run_at,created_at LIMIT 1""")
    result['query_errors']=errors
    return redact(result)


def main():
    priority=ROOT/'data/acceptance/reference-gap-priority-applied-20261103T151447478180Z-de862aea.json'
    raw=priority.read_bytes();selection=json.loads(raw)
    scope_ids=[row['scope']['id'] for row in selection['scopes']]
    first=observe(scope_ids)
    # Observe actual forward progress, not just a live role heartbeat.
    time.sleep(12)
    second=observe(scope_ids)
    result={'schema_version':'queue-runtime-readonly-diagnostic-1','checked_at':store.timestamp(),
      'read_only':True,'production_writes':0,'queue_changes':0,'service_restarts':0,
      'acceptance_recomputed':False,'source_total_recomputed':False,
      'priority_selection':{'path':str(priority),'sha256':hashlib.sha256(raw).hexdigest(),'scope_ids':scope_ids},
      'observations':[first,second],
      'host_runtime':json.loads((ROOT/'data/service/runtime.json').read_text('utf-8')),
      'log_tails':[file_tail(ROOT/'data/service'/name,12) for name in ('worker_linking.log','worker_historical.log')],
      'boundary':'Operational observations only; stored verified states and source-page counts do not establish a current exact corpus denominator or full two-year acceptance.'}
    path=ROOT/'data/acceptance'/('queue-runtime-diagnostic-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
    encoded=json.dumps(redact(result),ensure_ascii=False,indent=2,default=str).encode('utf-8')
    with path.open('xb') as stream:stream.write(encoded);stream.flush();os.fsync(stream.fileno())
    compact={'record':str(path),'sha256':hashlib.sha256(encoded).hexdigest(),'checked_at':result['checked_at']}
    for index,observation in enumerate((first,second),1):
        compact['observation_'+str(index)]={key:observation.get(key) for key in
          ('snapshot','running_tasks','priority_gap_scopes','census_current_policy','census_page_progress','audit_states','active_database_work','query_errors')}
    print(json.dumps(compact,ensure_ascii=False,default=str),flush=True)


if __name__=='__main__':main()
