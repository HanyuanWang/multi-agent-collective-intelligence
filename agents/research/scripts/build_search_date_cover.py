"""Build the narrow date cover used by broad searches without table evidence IO."""
import json,sys,time
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'scripts'),str(ROOT.parent/'.local-deps')]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store
from search_filter_indexes import canonical
name='paper_search_dates_cover'
definition='ON paper_index_state (candidate_id) INCLUDE (first_submitted_at,index_date,date_lower_bound,date_upper_bound,submission_date_status)'
stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
result={'started_at':store.timestamp(),'business_rows_changed':False,'reason':'Date state heap is 111728 pages with 109339 all-visible pages; a narrow covering index avoids fetching original evidence for every matching ID.'}
target=ROOT/'data/acceptance'/('search-date-cover-'+stamp+'.json')
with store.connection() as conn:
 conn.autocommit=True;conn.execute("SET lock_timeout='10min'");conn.execute("SET statement_timeout='10min'")
 lookup="""SELECT i.indisvalid,i.indisready,pg_get_indexdef(i.indexrelid) AS definition,pg_relation_size(i.indexrelid) AS index_bytes
 FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relname=%s AND n.nspname=current_schema()"""
 try:
  old=conn.execute(lookup,(name,)).fetchone()
  if old and not(old['indisvalid'] and old['indisready']):raise RuntimeError('Existing invalid cover retained')
  if not old:
   print(json.dumps({'building':name}),flush=True);conn.execute('CREATE INDEX CONCURRENTLY '+name+' '+definition)
  actual=conn.execute(lookup,(name,)).fetchone()
  if not actual or not(actual['indisvalid'] and actual['indisready']) or canonical(actual['definition'].replace(' USING btree ',' '))!=canonical('CREATE INDEX '+name+' '+definition):raise RuntimeError('Cover differs or invalid; preserved')
  result['index']=actual
  conn.execute('ANALYZE paper_index_state')
  body='-- Broad metadata retrieval reads dates from a narrow cover, then hydrates selected-page evidence.\nCREATE INDEX IF NOT EXISTS '+name+' '+definition+';\n'
  migration=ROOT/'migrations/027_search_date_cover.sql'
  if migration.exists():
   if migration.read_text('utf-8')!=body:raise RuntimeError('Existing migration differs; preserved')
  else:
   with migration.open('x',encoding='utf-8',newline='\n') as out:out.write(body)
  conn.execute('INSERT INTO schema_migrations(version) VALUES(%s) ON CONFLICT DO NOTHING',(migration.name,))
  result.update(passed=True,finished_at=store.timestamp())
 except Exception as exc:
  result['error']={'type':type(exc).__name__,'message':str(exc)[:500]};raise
 finally:
  with target.open('x',encoding='utf-8') as out:json.dump(result,out,ensure_ascii=False,indent=2)
  print(json.dumps({'receipt':str(target),'passed':result.get('passed',False)}),flush=True)
