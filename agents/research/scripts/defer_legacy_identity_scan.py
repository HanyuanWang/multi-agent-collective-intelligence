"""Explicitly defer only the identified legacy whole-corpus identity scan.

Checks the native owner PID, its PostgreSQL TCP connection, exact query family
and current queue claim. Cancellation preserves all durable rows/checkpoints.
"""
import argparse,hashlib,json,os,sys,time,uuid
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
import psutil
from psycopg.types.json import Jsonb
from rt_agent import store


def save(prefix,value):
    raw=json.dumps(value,ensure_ascii=False,indent=2,default=str).encode()
    path=ROOT/'data/acceptance'/(prefix+'-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
    with path.open('xb') as out:out.write(raw);out.flush();os.fsync(out.fileno())
    return {'path':str(path),'sha256':hashlib.sha256(raw).hexdigest()}


def main(apply=False):
    runtime=json.loads((ROOT/'data/service/runtime.json').read_text('utf-8'))
    owner=runtime['children']['worker_linking']['pid']
    db_port=urlsplit(os.environ['RT_DATABASE_URL']).port or 5432
    ports={c.laddr.port for c in psutil.Process(owner).net_connections(kind='tcp') if c.raddr and c.raddr.port==db_port}
    task=store.one("SELECT * FROM pipeline_queue WHERE kind='paper_identity_sweep' AND state='running' AND claimed_by=%s",('linking:'+str(owner),))
    active=store.rows('''SELECT pid,application_name,client_port,query,query_start,xact_start
      FROM pg_stat_activity WHERE datname=current_database() AND application_name='research-technology:linking'
      AND state='active' AND client_port=ANY(%s)''',(list(ports),))
    selected=[r for r in active if (r['query'].startswith('SELECT id,kind,candidate_key,canonical_url,first_seen_at,jsonb_strip_nulls(')
      and "FROM research_candidates WHERE kind='paper'" in r['query']) or
      (r['query'].startswith('SELECT v.id,v.candidate_id,v.source_url,jsonb_strip_nulls(')
       and 'FROM candidate_versions v JOIN research_candidates c' in r['query'])]
    report={'checked_at':store.timestamp(),'dry_run':not apply,'owner_pid':owner,'task':task,
      'matching_queries':selected,'cancelled_backends':[],'checkpoint_edited':False,'original_records_deleted':False}
    if apply and task and len(selected)==1:
        report['before']=save('identity-legacy-resource-before',report)
        fresh=store.one("SELECT * FROM pipeline_queue WHERE id=%s AND state='running' AND claimed_by=%s",(task['id'],task['claimed_by']))
        if not fresh:raise RuntimeError('Task claim changed; no cancellation applied')
        q=selected[0]
        cancelled=store.one('''SELECT pg_cancel_backend(pid) cancelled FROM pg_stat_activity
          WHERE pid=%s AND client_port=%s AND query=%s AND application_name='research-technology:linking' ''',
          (q['pid'],q['client_port'],q['query']))
        if cancelled and cancelled['cancelled']:report['cancelled_backends'].append(q['pid'])
        for _ in range(30):
            current=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],))
            if current['state']!='running':break
            time.sleep(1)
        if current['state']=='running':raise RuntimeError('Worker cancellation not acknowledged; queue unchanged')
        if current['state'] not in ('completed','paused','cancelled','canceled'):
            with store.connection() as conn:
                deferred=conn.execute("""UPDATE pipeline_queue SET state='budget_wait',next_run_at=now()+interval '6 hours',
                  claimed_by=NULL,error=%s WHERE id=%s AND state NOT IN ('running','completed','paused','cancelled','canceled') RETURNING *""",
                  (Jsonb({'code':'identity_legacy_scan_resource_wait','reason':'Replace unbounded whole-corpus scan with durable bounded global-identity processing',
                    'original_error':current['error'],'backup':report['before']}),task['id'])).fetchone()
                if deferred:
                    conn.execute('''INSERT INTO pipeline_events(task_id,role,stage,state,details)
                      VALUES(%s,'linking','legacy_identity_scan_resource_wait','budget_wait',%s)''',
                      (task['id'],Jsonb({'backup':report['before'],'checkpoint_preserved':True,'next_run_at':str(deferred['next_run_at'])})))
                    report['deferred_task']=deferred
    proof=save('identity-legacy-resource-'+('applied' if apply else 'dry-run'),report)
    print(json.dumps({'proof':proof,'matched_queries':len(selected),'task_found':bool(task),'cancelled_backends':report['cancelled_backends'],
      'task_state':report.get('deferred_task',{}).get('state')},ensure_ascii=False),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true')
    main(parser.parse_args().apply)
