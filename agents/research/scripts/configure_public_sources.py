"""Add the official ACL website distribution; preserve existing GitHub tasks."""
import json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from psycopg.types.json import Jsonb
from rt_agent import history,monitor_store as ms,public_sources,store

if __name__=='__main__':
 scope={'provider':'acl_anthology','manifest_url':'https://aclanthology.org/venues/acl/',
        'years':[2024,2025,2026],'target_start':history.START,'target_end':history.END,
        'source_distribution':'official_acl_website_bibtex','boundary':'This venue inventory is not all ACL Anthology'}
 with store.connection() as conn:
  venue=history.enqueue(conn,'historical','proceedings_page','acl-venue-website:'+ms.digest(scope),
                         {'scope':scope,'priority':'user_requested'})
 root=public_sources.seed()
 with store.connection() as conn:
  conn.execute("UPDATE pipeline_queue SET payload=payload||%s,next_run_at=now() WHERE id=%s AND state='queued' AND cursor='{}'::jsonb",
               (Jsonb({'priority':'user_requested'}),root))
 result={'configured_at':store.timestamp(),'acl_venue_task':venue,'all_catalog_task':root,
         'target_start':history.START,'target_end':history.END,'old_github_tasks_preserved':True,
         'boundary':'Two new public official distribution tasks; queue registration is not completed ingestion or coverage'}
 dest=ROOT/'data/acceptance'/('public-sources-config-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
 dest.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
 print(json.dumps({'record':str(dest),**result},ensure_ascii=False),flush=True)
