"""Plan official OAI overlap; retain all original full-history checkpoints."""
import json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import snapshot_tail,store
if __name__=='__main__':
    store.migrate()
    campaign=store.one("SELECT * FROM historical_campaigns WHERE target_start='2024-11-03' AND target_end='2026-11-02' ORDER BY created_at DESC LIMIT 1")
    result=snapshot_tail.seed(campaign['id'])
    path=ROOT/'data/acceptance'/('snapshot-tail-plan-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    path.write_text(json.dumps({'planned_at':store.timestamp(),**result,'existing_history_preserved':True},indent=2,default=str),encoding='utf-8')
    print(json.dumps({'record':str(path),**result},default=str),flush=True)
