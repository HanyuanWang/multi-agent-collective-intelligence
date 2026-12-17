"""Add native recovery tasks for missing pages of one preserved PMLR manifest.

No completed task, historical page, source body, candidate or version is changed.
The recovery identity binds the original immutable volume manifest and URL.
"""
import argparse,hashlib,json,os,sys,uuid
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from psycopg.types.json import Jsonb
from rt_agent import history,monitor_store as ms,store
PARENT='75bbbb48bb1d4583a73265a8fd35e796'
EXPECTED={'https://proceedings.mlr.press/v'+str(n) for n in (350,348,341,340,339,337,336,334,333,332,331,330,329,328)}
def manifest_digest(cursor):
    return ms.digest({'volumes':cursor['volumes'],'manifest':cursor['manifest']})
def save(prefix,doc):
    raw=json.dumps(doc,ensure_ascii=False,sort_keys=True,indent=2,default=str).encode('utf-8')
    path=ROOT/'data/acceptance'/(prefix+'-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
    with path.open('xb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
    return {'path':str(path),'sha256':hashlib.sha256(raw).hexdigest()}
def main(apply=False):
    with store.connection() as c:
        if not apply:c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        c.execute("SET LOCAL statement_timeout='20s'")
        q=c.execute('SELECT * FROM pipeline_queue WHERE id=%s'+(' FOR SHARE' if apply else ''),(PARENT,)).fetchone()
        h=c.execute('SELECT * FROM proceedings_harvests WHERE id=%s',(PARENT,)).fetchone()
        pages=c.execute('SELECT * FROM proceedings_pages WHERE harvest_id=%s',(PARENT,)).fetchall()
        if not q or not h or h['provider']!='pmlr' or q['state']!='completed':raise ValueError('Expected preserved completed PMLR manifest')
        scope=h['scope'];volumes=q['cursor'].get('volumes') or []
        if len(volumes)!=133 or q['cursor'].get('volume_index')!=133:raise ValueError('Frozen parent checkpoint changed')
        present={p['coverage'].get('volume_url') for p in pages}
        missing=[v['url'] for v in volumes if v['url'] not in present]
        if set(missing)!=EXPECTED:raise ValueError('Missing source-page scope differs from reviewed14 volumes')
        manifest_sha=manifest_digest(q['cursor'])
        proof={'checked_at':store.timestamp(),'dry_run':not apply,'parent_harvest_id':PARENT,'parent_manifest_sha256':manifest_sha,'parent_manifest_volume_count':len(volumes),'missing_volume_urls':missing,'tasks':[],'old_tasks_modified':False,'old_pages_modified':False,'local_paper_count_used_as_denominator':False}
        if apply:
            proof['backup']=save('before-pmlr-ledger-recovery',{'parent_queue':q,'parent_harvest':h,'original_pages':pages,'source_capability':c.execute("SELECT * FROM source_capabilities WHERE id='extension:pmlr'").fetchone()})
            for url in missing:
                child_scope={**scope,'volume_url':url}
                key='proceedings-ledger-repair:'+ms.digest([PARENT,manifest_sha,url])
                tid=history.enqueue(c,'historical','proceedings_page',key,{'scope':child_scope,'priority':'user_requested','repair_of_harvest':PARENT,'repair_manifest_sha256':manifest_sha,'repair_volume_url':url,'retained_parent_backup':proof['backup']})
                proof['tasks'].append({'id':tid,'volume_url':url})
            c.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'historical','missing_proceedings_ledgers_recovery_queued','queued',%s)",(PARENT,Jsonb({'repair_tasks':proof['tasks'],'manifest_sha256':manifest_sha,'backup':proof['backup']})))
    receipt=save('pmlr-ledger-recovery-'+('applied' if apply else 'dry-run'),proof)
    print(json.dumps({'receipt':receipt,'missing_volume_count':len(missing),'tasks':proof['tasks'],'parent_manifest_sha256':manifest_sha},ensure_ascii=False),flush=True)
if __name__=='__main__':
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
    p=argparse.ArgumentParser();p.add_argument('--apply',action='store_true');main(p.parse_args().apply)