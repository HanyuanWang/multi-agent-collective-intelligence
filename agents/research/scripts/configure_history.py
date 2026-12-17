"""Create the real two-year OAI task graph; idempotent, never deletes old jobs."""
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import history,normalization,store

if __name__=='__main__':
    store.migrate()
    extension_count=history.import_extensions()
    try:
        plan=history.plan()
    except Exception as exc:
        # A source discovery outage must not require another chat instruction.
        with store.connection() as conn:
            task=history.enqueue(conn,'historical','plan_campaign','plan-history-2024-11-03-2026-11-02',
                                 {'target_start':history.START,'target_end':history.END})
        plan={'pending_source_discovery_task':task,'error':{'code':getattr(exc,'code',type(exc).__name__),'message':str(exc)}}
    existing=normalization.seed_existing()
    record={'configured_at':store.timestamp(),'target_start':history.START,'target_end':history.END,
            'plan':plan,'existing_index_normalization':existing,'extension_registrations':extension_count,
            'whole_task_limit':None,'include_robotics':True}
    dest=ROOT/'data/acceptance'/('historical-plan-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    with dest.open('x',encoding='utf-8') as output:
        json.dump(record,output,ensure_ascii=False,indent=2)
    print(json.dumps({'record':str(dest),**record},ensure_ascii=False),flush=True)
