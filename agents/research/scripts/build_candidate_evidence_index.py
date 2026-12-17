"""Add a candidate-first evidence index; all original detail rows stay visible."""
import json,sys
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'scripts'),str(ROOT.parent/'.local-deps')]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store
from search_filter_indexes import canonical
name='research_entity_candidate_direct'
definition='ON research_entity_evidence (candidate_id)'
stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
result={'started_at':store.timestamp(),'business_rows_changed':False,'candidate_detail_where_changed':False,'index_name':name}
target=ROOT/'data/acceptance'/('search-candidate-evidence-index-'+stamp+'.json')
with store.connection() as conn:
 conn.autocommit=True;conn.execute("SET lock_timeout='15min'");conn.execute("SET statement_timeout='15min'")
 lookup="""SELECT i.indisvalid,i.indisready,pg_get_indexdef(i.indexrelid) AS definition,pg_relation_size(i.indexrelid) AS index_bytes
 FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relname=%s AND n.nspname=current_schema()"""
 try:
  old=conn.execute(lookup,(name,)).fetchone()
  if old and not(old['indisvalid'] and old['indisready']):raise RuntimeError('Existing invalid index retained')
  if not old:
   print(json.dumps({'building':name}),flush=True);conn.execute('CREATE INDEX CONCURRENTLY '+name+' '+definition)
  actual=conn.execute(lookup,(name,)).fetchone()
  if not actual or not(actual['indisvalid'] and actual['indisready']) or canonical(actual['definition'].replace(' USING btree ',' '))!=canonical('CREATE INDEX '+name+' '+definition):raise RuntimeError('Index differs or invalid; preserved')
  result['index']=actual
  conn.execute('ANALYZE research_entity_evidence')
  body='-- Direct evidence retrieval retains every candidate relation and prior version.\nCREATE INDEX IF NOT EXISTS '+name+' '+definition+';\n'
  migration=ROOT/'migrations/028_candidate_evidence_lookup.sql'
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
