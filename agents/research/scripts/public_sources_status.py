"""Read-only native website catalog progress, separate from its paper counts."""
import json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import public_sources,store

if __name__=='__main__':
 roots=store.rows("SELECT id,state,error,cursor FROM pipeline_queue WHERE kind='acl_manifest_expand' ORDER BY created_at")
 result={'checked_at':store.timestamp(),'catalogs':[public_sources.summary(row['id']) for row in roots],
   'website_venue_tasks':store.rows("SELECT id,state,error,cursor->>'volume_index' AS volume_index FROM pipeline_queue WHERE identity_key LIKE %s",('acl-venue-website:%',)),
   'acl_harvests':store.rows("SELECT id,provider,pages,records_seen,state,coverage->>'volume_url' AS last_volume FROM proceedings_harvests WHERE provider='acl_anthology'"),
   'boundary':'Source event/volume progress is not normalized unique paper count or global AI coverage'}
 target=ROOT/'data/acceptance'/('public-sources-status-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
 target.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
 print(json.dumps({'record':str(target),**result},ensure_ascii=False,default=str),flush=True)
