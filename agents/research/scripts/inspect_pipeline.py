"""Small read-only health queries, independent of the summary aggregation."""
import json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store
queries={
 'activity':"SELECT pid,application_name,state,wait_event_type,wait_event,left(query,200) AS query,now()-query_start AS duration FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() AND state<>'idle'",
 'candidates':"SELECT kind,count(*) AS n FROM research_candidates GROUP BY kind",
 'queue':"SELECT role,state,count(*) AS n FROM pipeline_queue GROUP BY role,state ORDER BY role,state",
 'failures':"SELECT id,role,kind,retry_count,error,cursor->>'offset' AS offset FROM pipeline_queue WHERE state='retry_wait' ORDER BY created_at LIMIT 12",
 'normalization_errors':"SELECT error->>'code' AS code,error->>'message' AS message,count(*) AS n FROM pipeline_queue WHERE role='normalization' AND state='retry_wait' GROUP BY error->>'code',error->>'message' LIMIT 10",
 'quarantine_errors':"SELECT id,left((payload->'records'->0->>'error'),700) AS error,payload->'records'->0->>'reason' AS reason FROM pipeline_queue WHERE kind='parse_quarantine' AND state='needs_review' LIMIT 8",
 'partition_counts':"SELECT partition_kind,state,count(*) AS n,sum(pages) AS pages,sum(target_records) AS target_records FROM historical_partitions GROUP BY partition_kind,state",
 'pages':"SELECT count(*) AS pages,sum(record_count) AS records FROM harvest_pages",
 'proceedings':"SELECT id,provider,pages,records_seen,state,coverage->>'volume_url' AS last_volume FROM proceedings_harvests",
 'runtime':"SELECT id,pid,heartbeat FROM service_runtime",
 'proceedings_tasks':"SELECT id,state,heartbeat,next_run_at,retry_count,error,cursor->>'volume_index' AS volume_index FROM pipeline_queue WHERE kind='proceedings_page'",
 'identity_sweep':"SELECT state,next_run_at,error,cursor FROM pipeline_queue WHERE kind='paper_identity_sweep'",
 'budgets':"SELECT role,window_start,used,daily_limit,next_reset_at FROM budget_windows",
}
for name,query in queries.items():
 print(json.dumps({name:store.rows(query)},ensure_ascii=False,default=str),flush=True)
