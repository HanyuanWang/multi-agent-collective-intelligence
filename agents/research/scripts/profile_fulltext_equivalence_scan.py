"""Read-only physical plan of exact maintenance SQL and one bounded scan."""
import ast,hashlib,json,sys,time
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store
from import_code_link_source_bundle import immutable


def main():
    path=ROOT/'rt_agent/fulltext_equivalence.py';text=path.read_text('utf-8');tree=ast.parse(text)
    choices=[n.value for n in ast.walk(tree) if isinstance(n,ast.Constant) and isinstance(n.value,str)
      and "q.role='fulltext' AND q.kind='acquire_candidate' AND q.created_at<=" in n.value]
    if len(choices)!=1:raise ValueError('Exact single source scan SQL could not be identified')
    sql=choices[0];plain=sql.replace(' FOR UPDATE OF q','')
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='12s'")
        cutoff=conn.execute('SELECT clock_timestamp() t').fetchone()['t'].isoformat()
        args=(cutoff,'1970-01-01T00:00:00Z','',1000)
        plan=conn.execute('EXPLAIN (FORMAT JSON) '+sql,args).fetchone()['QUERY PLAN']
        index=conn.execute("SELECT n.nspname,c.relname,i.indisvalid,pg_get_indexdef(c.oid) definition FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=current_schema() AND c.relname='fulltext_equivalence_old_queue_scan'").fetchone()
        began=time.monotonic();rows=conn.execute(plain,args).fetchall();elapsed=time.monotonic()-began
    report={'checked_at':store.timestamp(),'read_only':True,'production_writes':0,
      'module_path':str(path),'module_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
      'original_source_sql':sql,'original_source_sql_plan':plan,'existing_partial_index':index,
      'measured_scan_removes_only_row_locks':True,'bound':1000,'returned_tasks':len(rows),
      'elapsed_seconds':round(elapsed,6),'first_task_id':rows[0]['id'] if rows else None,
      'last_task_id':rows[-1]['id'] if rows else None,
      'returned_serialized_bytes':len(json.dumps(rows,default=str).encode()),
      'limit_is_batch_only_not_whole_task_cap':True}
    proof=immutable('fulltext-equivalence-scan-profile',report)
    print(json.dumps({'proof':proof,'partial_index':index,'rows':len(rows),'seconds':elapsed,
      'plan':plan},default=str),flush=True)

if __name__=='__main__':main()
