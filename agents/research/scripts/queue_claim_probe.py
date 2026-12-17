"""Read-only queue plan/cost diagnostics; never claims or locks a queue row."""
import json,os,sys,time,uuid
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store

CLAIM="""SELECT * FROM pipeline_queue WHERE role=%s AND state IN ('queued','retry_wait','budget_wait','waiting_children')
 AND next_run_at<=now() AND (%s::text[] IS NULL OR kind=ANY(%s::text[]))
 AND (%s::text[] IS NULL OR kind<>ALL(%s::text[]))
 ORDER BY CASE WHEN payload->>'force'='true' THEN 0
 WHEN payload->>'priority' IN ('user_requested','bulk_bootstrap') THEN 1 ELSE 2 END,
 next_run_at,created_at LIMIT 1"""

def probe(analyze=True,claim_timing=True):
    out={'checked_at':store.timestamp(),'boundary':'SELECT and EXPLAIN only. No FOR UPDATE ANALYZE, queue claim, update, index build or restart.'}
    with store.connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        def run(name,sql,args=(),timeout=5000):
            start=time.monotonic()
            try:
                with conn.transaction():
                    conn.execute("SELECT set_config('statement_timeout',%s,true)",(str(timeout),))
                    result=conn.execute(sql,args).fetchall()
                out[name]={'duration_seconds':round(time.monotonic()-start,3),'rows':result}
            except Exception as exc:out[name]={'duration_seconds':round(time.monotonic()-start,3),'error':{'type':type(exc).__name__,'message':str(exc)[:500]}}
        run('activity_before',"""SELECT pid,application_name,state,wait_event_type,wait_event,
          extract(epoch FROM now()-query_start) AS query_seconds,left(query,420) AS query
          FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()
          AND state<>'idle' ORDER BY query_start LIMIT 22""")
        run('queue_storage_by_role_state',"""SELECT role,state,count(*) AS tasks,sum(pg_column_size(payload)) AS payload_storage_bytes,
          max(pg_column_size(payload)) AS largest_payload_storage_bytes FROM pipeline_queue GROUP BY role,state ORDER BY 1,2""")
        run('indexes',"""SELECT c.relname,i.indisvalid,i.indisready,pg_get_indexdef(i.indexrelid) AS definition
          FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid WHERE i.indrelid='pipeline_queue'::regclass ORDER BY c.relname""")
        for role,kinds,excluded in [('normalization',None,None),('historical',['bulk_snapshot_download','bulk_snapshot_scan'],None),('linking',None,None)]:
            args=(role,kinds,kinds,excluded,excluded)
            run('plan_'+role,'EXPLAIN (FORMAT JSON) '+CLAIM,args)
            # Planning the real locking statement is read-only. Do not ANALYZE
            # it: executing it would claim locks even if later rolled back.
            run('locking_plan_'+role,'EXPLAIN (FORMAT JSON) '+CLAIM.replace(' LIMIT 1',' FOR UPDATE SKIP LOCKED LIMIT 1'),args)
            if analyze and claim_timing and role=='normalization':
                run('timing_actual_order','EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) '+CLAIM,args,timeout=10000)
                baseline=CLAIM[:CLAIM.index(' ORDER BY')]+' ORDER BY next_run_at,created_at LIMIT 1'
                run('timing_no_payload_expression','EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) '+baseline,args,timeout=10000)
        campaign=conn.execute("SELECT id FROM historical_campaigns WHERE target_start='2024-11-03' AND target_end='2026-11-02' ORDER BY created_at DESC LIMIT 1").fetchone()
        tail_ids=[row['partition_id'] for row in conn.execute('SELECT partition_id FROM snapshot_oai_tails WHERE campaign_id=%s',(campaign['id'],))] if campaign else []
        harvest=conn.execute('SELECT id FROM proceedings_harvests ORDER BY created_at LIMIT 1').fetchone()
        if harvest:
            query="SELECT count(*) n FROM pipeline_queue WHERE role='normalization' AND payload->>'job_id'=%s AND state<>'completed'"
            run('normalization_job_lookup_plan','EXPLAIN (FORMAT JSON) '+query,(harvest['id'],))
            if analyze and not claim_timing:run('normalization_job_lookup_timing','EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) '+query,(harvest['id'],),timeout=3000)
        bulk="SELECT kind,state,count(*) n FROM pipeline_queue WHERE payload->>'snapshot_id'=%s AND kind IN ('bulk_metadata_page','bulk_taxonomy_page') GROUP BY kind,state"
        run('bulk_snapshot_lookup_plan','EXPLAIN (FORMAT JSON) '+bulk,('cornell-arxiv-v310',))
        if tail_ids:
            original="""SELECT q.kind,q.state,count(*) n FROM pipeline_queue q WHERE q.role='normalization'
             AND (q.payload->>'partition_id'=ANY(%s) OR EXISTS(SELECT 1 FROM harvest_pages p
             WHERE p.id=q.payload->>'page_id' AND p.partition_id=ANY(%s))) GROUP BY q.kind,q.state"""
            union="""SELECT q.kind,q.state,count(*) n FROM pipeline_queue q JOIN (
              SELECT id FROM pipeline_queue WHERE role='normalization' AND payload->>'partition_id'=ANY(%s)
              UNION SELECT child.id FROM harvest_pages p JOIN pipeline_queue child
              ON child.role='normalization' AND child.payload->>'page_id'=p.id WHERE p.partition_id=ANY(%s)
             ) matches ON matches.id=q.id GROUP BY q.kind,q.state"""
            run('tail_original_plan','EXPLAIN (FORMAT JSON) '+original,(tail_ids,tail_ids))
            run('tail_union_plan','EXPLAIN (FORMAT JSON) '+union,(tail_ids,tail_ids))
            if analyze and not claim_timing:
                run('tail_original_timing','EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) '+original,(tail_ids,tail_ids),timeout=3000)
                run('tail_union_timing','EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) '+union,(tail_ids,tail_ids),timeout=3000)
        run('activity_after',"""SELECT pid,application_name,state,wait_event_type,wait_event,
          extract(epoch FROM now()-query_start) AS query_seconds,left(query,420) AS query
          FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()
          AND state<>'idle' ORDER BY query_start LIMIT 22""")
    target=ROOT/'data/acceptance'/('queue-claim-probe-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
    with target.open('x',encoding='utf-8') as output:json.dump(out,output,ensure_ascii=False,indent=2,default=str)
    summary={key:{field:value[field] for field in ('duration_seconds','error') if field in value} for key,value in out.items() if isinstance(value,dict)}
    print(json.dumps({'record':str(target),'summary':summary},ensure_ascii=False),flush=True)
    return out,target

if __name__=='__main__':probe('--plans-only' not in sys.argv,'--lookups-only' not in sys.argv)
