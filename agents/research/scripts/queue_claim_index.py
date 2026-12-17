"""Build only verified queue lookup indexes online, preserving queue semantics.

Production uses CREATE INDEX CONCURRENTLY; the transactional migration is exposed
only after every index has a valid/ready catalog receipt. Existing invalid or
conflicting indexes are retained and reported instead of dropped or replaced.
"""
import json,os,re,sys,time,uuid
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
import psycopg
from psycopg.rows import dict_row

DEFINITIONS=[
 ('pipeline_queue_priority_claim',"""ON pipeline_queue (role,
   (CASE WHEN payload->>'force'='true' THEN 0
    WHEN payload->>'priority' IN ('user_requested','bulk_bootstrap') THEN 1 ELSE 2 END),
   next_run_at,created_at) WHERE state IN ('queued','retry_wait','budget_wait','waiting_children')"""),
 ('pipeline_normalization_partition_lookup',"ON pipeline_queue ((payload->>'partition_id'),state) WHERE role='normalization'"),
 ('pipeline_normalization_page_lookup',"ON pipeline_queue ((payload->>'page_id'),state) WHERE role='normalization'"),
 ('pipeline_normalization_job_lookup',"ON pipeline_queue ((payload->>'job_id'),state) WHERE role='normalization'"),
 ('pipeline_bulk_snapshot_lookup',"ON pipeline_queue ((payload->>'snapshot_id'),kind,state) WHERE kind IN ('bulk_metadata_page','bulk_taxonomy_page')")]


def build():
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]
    evidence=ROOT/'data/acceptance'/('queue-claim-index-build-'+stamp+'.json')
    report={'started_at':datetime.now(timezone.utc).isoformat(),'queue_rows_changed':False,'priority_semantics_changed':False,'indexes':[],'migration_published':False}
    dsn=os.environ['RT_DATABASE_URL']
    with psycopg.connect(dsn,row_factory=dict_row,connect_timeout=15,autocommit=True,application_name='research-technology:queue-index-online') as conn:
        if os.environ.get('RT_TEST_SCHEMA') or conn.execute('SELECT current_schema() AS name').fetchone()['name']!='public':
            raise RuntimeError('Online production helper requires the existing public service schema')
        # CONCURRENTLY waits for existing transactions without blocking ordinary
        # queue inserts/updates. Permit a bounded old-claim wait while it drains.
        conn.execute("SET lock_timeout='2min'")
        conn.execute("SET statement_timeout='10min'")
        try:
            for name,definition in DEFINITIONS:
                before=conn.execute('''SELECT i.indisvalid,i.indisready,pg_get_indexdef(i.indexrelid) AS definition
                  FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid JOIN pg_namespace n ON n.oid=c.relnamespace
                  WHERE c.relname=%s AND n.nspname=current_schema()''',(name,)).fetchone()
                if before and not (before['indisvalid'] and before['indisready']):
                    raise RuntimeError('Existing invalid index retained; needs explicit diagnosis: '+name)
                start=time.monotonic();print(json.dumps({'stage':'building' if not before else 'checking_existing','index':name}),flush=True)
                if not before:conn.execute('CREATE INDEX CONCURRENTLY '+name+' '+definition)
                receipt=conn.execute('''SELECT c.relname,i.indisvalid,i.indisready,pg_get_indexdef(i.indexrelid) AS definition,
                  pg_relation_size(c.oid) AS index_bytes FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid
                  JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relname=%s AND n.nspname=current_schema()''',(name,)).fetchone()
                if not receipt or not receipt['indisvalid'] or not receipt['indisready']:
                    raise RuntimeError('Online index lacks a valid/ready catalog receipt: '+name)
                receipt['duration_seconds']=round(time.monotonic()-start,3);receipt['created_by_this_run']=not bool(before)
                report['indexes'].append(receipt)
                print(json.dumps({'stage':'verified','index':name,'duration_seconds':receipt['duration_seconds'],'index_bytes':receipt['index_bytes']}),flush=True)
            migration=ROOT/'migrations/022_pipeline_queue_priority_indexes.sql'
            text='-- Production installed online with CREATE INDEX CONCURRENTLY; catalog receipts retained.\n-- Fresh databases create the same selective indexes transactionally.\n'+''.join('CREATE INDEX IF NOT EXISTS '+name+' '+definition+';\n' for name,definition in DEFINITIONS)
            if migration.exists():
                if migration.read_text('utf-8')!=text:raise RuntimeError('Existing migration differs; retained unchanged')
            else:
                with migration.open('x',encoding='utf-8') as output:output.write(text)
            report.update(migration_published=True,migration_path=str(migration),completed_at=datetime.now(timezone.utc).isoformat())
        except Exception as exc:
            report['error']={'type':type(exc).__name__,'message':str(exc)[:600]}
            raise
        finally:
            with evidence.open('x',encoding='utf-8') as output:json.dump(report,output,ensure_ascii=False,indent=2,default=str)
            print(json.dumps({'evidence':str(evidence),'verified_indexes':len(report['indexes']),'migration_published':report['migration_published'],'error':report.get('error')}),flush=True)
    return report


if __name__=='__main__':build()
