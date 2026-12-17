"""Cancel only the identified diagnostic SELECT started by this development run."""
import json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store
with store.connection() as conn:
 row=conn.execute("""SELECT pid,pg_cancel_backend(pid) AS cancelled FROM pg_stat_activity
  WHERE pid=11316 AND datname=current_database() AND state='active'
    AND query LIKE 'WITH base AS (%' AND query_start<clock_timestamp()-interval '5 minutes'""").fetchone()
print(json.dumps({'own_stale_snapshot':row,'purpose':'Release obsolete query plan blocking forward schema migration; no data deleted'}),flush=True)
