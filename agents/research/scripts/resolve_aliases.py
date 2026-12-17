"""Apply additive identity ledger and resolve only proven repository aliases."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import aliases,store

if __name__=='__main__':
    before=store.one('SELECT count(*) AS n FROM research_candidates')['n']
    store.migrate()
    count=aliases.backfill()
    result={'captured_at':store.timestamp(),'new_resolved_aliases':count,
       'raw_candidates_before':before,'raw_candidates_after':store.one('SELECT count(*) AS n FROM research_candidates')['n'],
       'conflicts_kept':store.one('SELECT count(*) AS n FROM candidate_alias_conflicts')['n'],
       'current_candidate_view':store.one("SELECT count(*) AS n FROM research_candidates c WHERE NOT EXISTS(SELECT 1 FROM candidate_aliases a WHERE a.alias_candidate_id=c.id)")['n'],
       'policy':'No old candidate/version/observation/evidence rewritten; distinct known repository IDs never merged'}
    dest=ROOT/'data/acceptance'/('candidate-aliases-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    with dest.open('x',encoding='utf-8') as out:
        json.dump(result,out,ensure_ascii=False,indent=2)
    print(json.dumps(result),flush=True)
