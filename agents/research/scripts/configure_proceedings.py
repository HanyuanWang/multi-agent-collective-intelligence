"""Register full official-volume metadata tasks, not a top-N paper selection."""
import json
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import history,monitor_store as ms,store

if __name__=='__main__':
    store.migrate()
    scopes=[{'provider':'pmlr','volume_url':'https://proceedings.mlr.press/v267/','years':[2025],
             'target_start':history.START,'target_end':history.END},
            {'provider':'pmlr','years':[2024,2025,2026],'target_start':history.START,'target_end':history.END},
            {'provider':'acl_anthology','years':[2024,2025,2026],'target_start':history.START,'target_end':history.END}]
    tasks=[]
    with store.connection() as conn:
        for scope in scopes:
            tasks.append(history.enqueue(conn,'historical','proceedings_page','proceedings:'+ms.digest(scope),{'scope':scope}))
    campaign=store.one('SELECT id FROM historical_campaigns ORDER BY created_at DESC LIMIT 1')
    audits=history.seed_audits(campaign['id']) if campaign else 0
    identity_sweep=history.seed_identity_sweep()
    print(json.dumps({'proceedings_tasks':tasks,'independent_audit_scopes':audits,'no_total_item_limit':True}),flush=True)
