"""Activate only the verified official-public manifest; no account or paid cloud."""
import json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import bulk_snapshot,store
if __name__=='__main__':
 store.migrate();result=bulk_snapshot.seed()
 with store.connection() as conn:
  conn.execute("UPDATE pipeline_queue SET next_run_at=now()-interval '1 day' WHERE id=%s AND state IN ('queued','retry_wait')",(result['download_task_id'],))
 path=ROOT/'data/acceptance'/('snapshot-activation-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
 path.write_text(json.dumps({'activated_at':store.timestamp(),**result,'no_account_or_paid_service':True,
  'boundary':'Source metadata ZIP only; download verification is required before indexing; OAI tail and independent coverage checks remain required'},indent=2,default=str),encoding='utf-8')
 print(json.dumps({'record':str(path),**result}),flush=True)
