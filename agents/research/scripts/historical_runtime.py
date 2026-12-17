"""Read-only production snapshot; local counts are not corpus denominators."""
import json
import sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import historical_api,store

def snapshot():
    return {
        'database_summary':historical_api.database_summary(),
        'pipeline':historical_api.pipeline_status(),
        'proceedings':store.rows('SELECT * FROM proceedings_harvests'),
        'normalization_failures':store.rows("SELECT id,state,retry_count,error,cursor FROM pipeline_queue WHERE role='normalization' AND state IN ('retry_wait','needs_review') ORDER BY created_at LIMIT 30"),
        'recent_oai_pages':store.rows('SELECT id,partition_id,source_url,acquired_at,record_count FROM harvest_pages ORDER BY acquired_at DESC LIMIT 5'),
        'source_extensions':historical_api.source_capabilities(),
        'native_host':json.loads((ROOT/'data/service/runtime.json').read_text('utf-8')),
    }

if __name__=='__main__':
    result=snapshot()
    target=ROOT/'data/acceptance'/('historical-runtime-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    target.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    summary={k:v for k,v in result['database_summary'].items() if k!='historical'}
    summary['historical']={k:result['database_summary']['historical'][k] for k in ('pages','records_seen','completed_partitions','total_partitions','verified_complete')}
    summary['roles']=[{'role':r['role'],'runtime_state':r['runtime_state'],'queue_states':r['queue_states']} for r in result['pipeline']['roles']]
    summary['normalization_failures']=result['normalization_failures'][:3]
    print(json.dumps({'snapshot':str(target),'summary':summary},ensure_ascii=False,default=str),flush=True)
