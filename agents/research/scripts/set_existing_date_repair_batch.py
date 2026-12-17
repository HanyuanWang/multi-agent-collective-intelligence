"""Change only a local repair's batch size after preserving its full task row."""
import argparse,hashlib,json,os,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--task-id',required=True);parser.add_argument('--lines',type=int,default=200000)
    args=parser.parse_args()
    if not 1<=args.lines<=500000:raise ValueError('Batch lines outside the tested streaming bounds')
    with store.connection() as conn:
        row=conn.execute("SELECT * FROM pipeline_queue WHERE id=%s AND kind='snapshot_existing_date_repair' FOR UPDATE",(args.task_id,)).fetchone()
        if not row or row['state'] not in ('queued','running','retry_wait','waiting_children','budget_wait'):
            raise ValueError('Only an active existing-date repair task may be configured')
        path=ROOT/'data/acceptance'/('existing-date-batch-before-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
        raw=json.dumps(row,ensure_ascii=False,sort_keys=True,indent=2,default=str).encode('utf-8')
        with path.open('xb') as output:output.write(raw);output.flush();os.fsync(output.fileno())
        changed=conn.execute("UPDATE pipeline_queue SET payload=jsonb_set(payload,'{batch_lines}',to_jsonb(%s::integer),true) WHERE id=%s RETURNING *",(args.lines,args.task_id)).fetchone()
        if any(changed[key]!=value for key,value in row.items() if key!='payload'):
            raise RuntimeError('Task state or checkpoint changed; configuration rolled back')
        expected=dict(row['payload'],batch_lines=args.lines)
        if changed['payload']!=expected:raise RuntimeError('Non-batch payload changed; rolled back')
        conn.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'historical','local_streaming_batch_configured',%s,%s::jsonb)",
            (row['id'],row['state'],json.dumps({'previous_lines':row['payload'].get('batch_lines'),'new_lines':args.lines,
             'backup_path':str(path),'backup_sha256':hashlib.sha256(raw).hexdigest(),'source_scope_and_cursor_preserved':True})))
    print(json.dumps({'task_id':args.task_id,'previous_lines':row['payload'].get('batch_lines'),'new_lines':args.lines,
        'backup_path':str(path),'backup_sha256':hashlib.sha256(raw).hexdigest(),'state_and_cursor_preserved':True}),flush=True)
