"""Read-only original52 source history progress; no inferred org completeness."""
from datetime import datetime,timezone
from pathlib import Path
import hashlib,json,sys
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store


def main():
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='15s'")
        rows=conn.execute('''SELECT i.id,i.source_id,s.config->>'name' source_name,i.task_id,i.provider,
          i.target_start,i.target_end,i.state,i.generation,i.source_total,jsonb_array_length(i.source_ids) source_id_count,
          i.pagination_complete,i.parse_failures,i.identity_verified,i.updated_at,q.state task_state,q.error,q.cursor,q.heartbeat,q.next_run_at,
          (SELECT count(*) FROM source_history_pages p WHERE p.inventory_id=i.id) saved_source_pages,
          (SELECT count(*) FROM source_history_failures f WHERE f.inventory_id=i.id) saved_failure_observations,
          (SELECT count(*) FROM pipeline_queue n WHERE n.role='normalization' AND n.payload->>'job_id'=q.id) normalization_pages,
          (SELECT count(*) FROM pipeline_queue n WHERE n.role='normalization' AND n.payload->>'job_id'=q.id AND n.state<>'completed') pending_normalization_pages
          FROM source_history_inventories i JOIN source_registry s ON s.id=i.source_id JOIN pipeline_queue q ON q.id=i.task_id
          ORDER BY i.source_id''').fetchall()
        pages=conn.execute('''SELECT p.id,p.inventory_id,p.generation,p.source_url,p.raw_sha256,p.raw_path,p.source_total,
          jsonb_array_length(p.source_ids) source_ids,jsonb_array_length(p.parse_failures) parse_failures,p.checked_at,p.exhausted
          FROM source_history_pages p ORDER BY p.checked_at DESC LIMIT 20''').fetchall()
        observed=conn.execute('SELECT now() t').fetchone()['t']
        active=conn.execute("""SELECT id,kind,state,claimed_by,heartbeat,next_run_at,
          payload->>'priority' priority,payload->>'force' force FROM pipeline_queue
          WHERE role='historical' AND state='running' ORDER BY heartbeat LIMIT 8""").fetchall()
        due=conn.execute("""SELECT id,kind,state,next_run_at,payload->>'priority' priority,payload->>'force' force
          FROM pipeline_queue WHERE role='historical' AND state IN ('queued','retry_wait','budget_wait','waiting_children')
          AND next_run_at<=now() AND kind<>ALL(%s)
          ORDER BY CASE WHEN payload->>'force'='true' THEN 0 WHEN payload->>'priority' IN ('user_requested','bulk_bootstrap') THEN 1 ELSE 2 END,
          next_run_at,created_at LIMIT 8""",(['bulk_snapshot_scan','snapshot_existing_date_repair','fulltext_equivalence_maintenance','independent_census'],)).fetchall()
    report={'checked_at':str(observed),'read_only':True,'whole_organization_or_person_complete_claimed':False,
      'total_original_sources':52,'actual_source_inventories':len(rows),'actual_unique_sources':len({r['source_id'] for r in rows}),'sources':rows,'recent_source_pages':pages,
      'historical_running_tasks':active,'historical_general_lane_due_order':due,
      'completed_source_queries':sum(r['provider']=='arxiv_author_query' and r['pagination_complete'] for r in rows),
      'enumerated_html_frontiers_with_unverifiable_denominators':sum(r['provider']=='official_link_frontier' and r['pagination_complete'] for r in rows)}
    raw=json.dumps(report,ensure_ascii=False,indent=2,default=str).encode('utf-8')
    p=ROOT/'data/acceptance'/('source-history-status-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    with p.open('xb') as stream:stream.write(raw)
    print(json.dumps({'proof':str(p),'sha256':hashlib.sha256(raw).hexdigest(),'source_count':len(rows),
      'source_pages':sum(r['saved_source_pages'] for r in rows),'completed_queries':report['completed_source_queries'],
      'normalized_page_handoffs':sum(r['normalization_pages'] for r in rows),
      'queue_states':{state:sum(r['task_state']==state for r in rows) for state in sorted({r['task_state'] for r in rows})}},ensure_ascii=False),flush=True)


if __name__=='__main__':main()
