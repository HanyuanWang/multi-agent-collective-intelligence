"""Build additive search-field indexes online before publishing migration 026.

No existing indexes or business rows are replaced/deleted. A conflicting or
invalid index remains an explicit failure. Every index has a catalog receipt.
"""
import json,os,re,sys,time
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store

VERSION='026_search_field_indexes.sql'
DEFINITIONS=[
 ('candidate_title_terms',"ON research_candidates USING gin (to_tsvector('simple',title))"),
 ('candidate_author_terms',"ON research_candidates USING gin (to_tsvector('simple',COALESCE(metadata->'authors','[]'::jsonb)::text))"),
 ('candidate_source_categories',"ON research_candidates USING gin (COALESCE(metadata->'categories','[]'::jsonb))"),
 ('candidate_doi_exact',"ON research_candidates (lower(COALESCE(metadata->>'doi',metadata->>'DOI')))"),
 ('candidate_url_exact',"ON research_candidates (lower(rtrim(canonical_url,'/')))"),
]

def canonical(value):
    parts=re.split(r"('(?:''|[^'])*')",value)
    return ''.join(p if i%2 else re.sub(r'\s+|::text|::regconfig|public[.]','',p).lower().replace('(', '').replace(')', '') for i,p in enumerate(parts))

def build():
    if os.environ.get('RT_TEST_SCHEMA'):raise RuntimeError('Online deployment must use the real service schema')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    path=ROOT/'data/acceptance'/('search-field-indexes-'+stamp+'.json')
    result={'started_at':store.timestamp(),'business_rows_changed':False,'indexes':[],'migration_published':False}
    with store.connection() as conn:
        conn.autocommit=True
        if conn.execute('SELECT current_schema() AS name').fetchone()['name']!='public':raise RuntimeError('Expected service public schema')
        conn.execute("SET lock_timeout='10min'");conn.execute("SET statement_timeout='10min'")
        try:
            for name,definition in DEFINITIONS:
                query="""SELECT i.indisvalid,i.indisready,pg_get_indexdef(i.indexrelid) AS definition,
                  pg_relation_size(i.indexrelid) AS index_bytes FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid
                  JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relname=%s AND n.nspname=current_schema()"""
                old=conn.execute(query,(name,)).fetchone();start=time.monotonic()
                if old and not(old['indisvalid'] and old['indisready']):
                    failed=ROOT/'data/acceptance/search-field-indexes-20261105T040217579373Z.json'
                    owned_failure=json.loads(failed.read_text('utf-8')) if failed.exists() else {}
                    approved=('--repair-own-failed-title' in sys.argv and name=='candidate_title_terms'
                        and owned_failure.get('error',{}).get('type')=='LockNotAvailable'
                        and owned_failure.get('indexes')==[] and old['indisready']
                        and canonical(old['definition'].replace(' USING btree ',' '))==canonical('CREATE INDEX '+name+' '+definition))
                    if not approved:raise RuntimeError('Existing invalid index preserved: '+name)
                    # Only our first newly created index, whose exact DDL and
                    # failed-run receipt match, may be recovered. PostgreSQL
                    # owns the concurrent rebuild and atomic index swap.
                    result['recovery']={'index':name,'prior_catalog':old,'prior_failure_receipt':str(failed),
                        'method':'REINDEX INDEX CONCURRENTLY','business_rows_changed':False}
                    print(json.dumps({'recovering_own_failed_index':name}),flush=True)
                    conn.execute('REINDEX INDEX CONCURRENTLY '+name)
                if not old:
                    print(json.dumps({'building':name}),flush=True)
                    conn.execute('CREATE INDEX CONCURRENTLY '+name+' '+definition)
                actual=conn.execute(query,(name,)).fetchone()
                expected='CREATE INDEX '+name+' '+definition
                # pg_get_indexdef writes USING btree for the default method.
                actual_ddl=actual['definition'].replace(' USING btree ',' ')
                if not(actual['indisvalid'] and actual['indisready']) or canonical(actual_ddl)!=canonical(expected):
                    raise RuntimeError('Index differs from expected definition; preserved: '+name)
                item=dict(actual,name=name,created=not bool(old),seconds=round(time.monotonic()-start,3))
                result['indexes'].append(item);print(json.dumps(item),flush=True)
            conn.execute('ANALYZE research_candidates')
            migration=ROOT/'migrations'/VERSION
            body='-- Production built and verified online; additive field-search indexes.\n'+''.join('CREATE INDEX IF NOT EXISTS '+name+' '+ddl+';\n' for name,ddl in DEFINITIONS)
            if migration.exists():
                if migration.read_text('utf-8')!=body:raise RuntimeError('Existing migration differs; preserved')
            else:
                with migration.open('x',encoding='utf-8',newline='\n') as out:out.write(body)
            conn.execute('INSERT INTO schema_migrations(version) VALUES(%s) ON CONFLICT DO NOTHING',(VERSION,))
            result.update(migration_published=True,finished_at=store.timestamp())
        except Exception as exc:
            result['error']={'type':type(exc).__name__,'message':str(exc)[:500]};raise
        finally:
            with path.open('x',encoding='utf-8') as out:json.dump(result,out,ensure_ascii=False,indent=2)
            print(json.dumps({'receipt':str(path),'indexes_verified':len(result['indexes'])}),flush=True)
    return result

if __name__=='__main__':build()
