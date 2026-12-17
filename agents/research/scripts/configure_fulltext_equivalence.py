"""Dry-default seed of the bounded, native fulltext-equivalence maintenance."""
import argparse,json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import fulltext_equivalence as eq,history,store
from import_code_link_source_bundle import immutable


def run(apply=False):
    with store.connection() as conn:
        if not apply:conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='15s'")
        cutoff=conn.execute('SELECT clock_timestamp() t').fetchone()['t'].isoformat()
        counts=conn.execute("SELECT state,count(*) n FROM pipeline_queue WHERE role='fulltext' AND kind='acquire_candidate' AND created_at<=%s::timestamptz GROUP BY state",(cutoff,)).fetchall()
        previous=conn.execute("SELECT id,state,payload,cursor,error FROM pipeline_queue WHERE kind=%s ORDER BY created_at",(eq.KIND,)).fetchall()
        result={'checked_at':store.timestamp(),'dry_run':not apply,'frozen_cutoff':cutoff,'before_queue_counts':counts,
          'previous_maintenance_tasks':previous,'network_requests':0,'source_tasks_deleted':0,'metadata_versions_deleted':0}
        if apply:
            if not conn.execute("SELECT to_regclass('fulltext_content_equivalences') present").fetchone()['present']:
                raise RuntimeError('Reviewed migration024 must be installed before enqueue')
            if any(q['state'] not in ('completed','completed_with_gaps') for q in previous):
                result['existing_active_task_preserved']=True
            else:
                result['backup']=immutable('before-fulltext-equivalence-seed',result)
                tid=history.enqueue(conn,'historical',eq.KIND,'fulltext-equivalence:'+cutoff,
                  {'cutoff':cutoff,'batch_size':1000,'priority':'bulk_bootstrap','whole_task_limit':None,
                   'original_task_ledger':'fulltext_content_parents/fulltext_content_equivalences'})
                result['task_id']=tid
    proof=immutable('fulltext-equivalence-configuration-'+('applied' if apply else 'dry-run'),result)
    print(json.dumps({'proof':proof,'task_id':result.get('task_id'),'before_queue_counts':counts,'dry_run':not apply},ensure_ascii=False),flush=True)

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8');parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true')
    run(parser.parse_args().apply)
