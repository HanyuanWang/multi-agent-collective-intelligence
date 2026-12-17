"""Register the approved official arXiv metadata snapshot and durable download."""
import json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import bulk_snapshot,store

if __name__=='__main__':
 store.migrate()
 result={'configured_at':store.timestamp(),**bulk_snapshot.seed(),
  'boundary':'Download registration only. The source MD5, archive SHA256, complete ZIP CRC, member size and snapshot cutoff must be verified before trusted indexing; OAI tail and independent census remain required.'}
 target=ROOT/'data/acceptance'/('bulk-snapshot-activation-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
 target.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
 print(json.dumps({'record':str(target),**result},ensure_ascii=False),flush=True)
