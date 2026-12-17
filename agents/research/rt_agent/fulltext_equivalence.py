"""Durable old-task coalescing, never equating metadata rows with fetched text."""
from datetime import datetime,timezone
import hashlib,re
from pathlib import Path
from .storage_paths import stored_path
from psycopg.types.json import Jsonb
from . import acquisition,history,store

KIND='fulltext_equivalence_maintenance'
ACTIVE={'queued','retry_wait','budget_wait'}
PROTECTED={'paused','cancelled','canceled'}


def content_key(candidate_key,version_label):
    if (not isinstance(candidate_key,str) or not candidate_key.startswith('arxiv:')
       or not acquisition._arxiv_id('https://arxiv.org/abs/'+candidate_key[6:])
       or not re.fullmatch(r'v[1-9]\d*',str(version_label))):return None
    return candidate_key+':'+version_label


def _manual(conn,task_id):
    return bool(conn.execute("SELECT EXISTS(SELECT 1 FROM research_jobs WHERE id=%s AND (status IN ('paused','cancelled','canceled') OR requested_action IS NOT NULL)) yes",(task_id,)).fetchone()['yes'])


def process(task):
    payload=task['payload'];cursor=dict(task['cursor']);limit=max(1,min(1000,int(payload.get('batch_size',1000))))
    cutoff=payload.get('cutoff')
    if not cutoff:raise ValueError('A frozen source queue cutoff is required')
    last_at=cursor.get('last_created_at') or '1970-01-01T00:00:00Z';last_id=cursor.get('last_id','')
    counts={key:0 for key in ('scanned','parents','children','unknown_version','protected','running_skipped')}
    parent_ids=set()
    with store.connection() as conn:
        conn.execute("SET LOCAL lock_timeout='5s'")
        live=conn.execute('SELECT * FROM pipeline_queue WHERE id=%s FOR UPDATE',(task['id'],)).fetchone()
        if not live or live['state'] in PROTECTED:return {'state':'protected'}
        if live['cursor']!=task['cursor']:return {'state':'checkpoint_already_advanced'}
        rows=conn.execute('''SELECT q.id,q.created_at,to_jsonb(q) original_task,
          c.candidate_key,c.kind candidate_kind,v.version_label,v.candidate_id version_candidate
          FROM pipeline_queue q LEFT JOIN research_candidates c ON c.id=q.payload->>'candidate_id'
          LEFT JOIN candidate_versions v ON v.id=q.payload->>'metadata_version_id'
          WHERE q.role='fulltext' AND q.kind='acquire_candidate' AND q.created_at<=%s::timestamptz
          AND (q.created_at,q.id)>(%s::timestamptz,%s) ORDER BY q.created_at,q.id LIMIT %s FOR UPDATE OF q''',
          (cutoff,last_at,last_id,limit)).fetchall()
        budget=conn.execute('SELECT *,CURRENT_DATE today FROM budget_windows WHERE role=%s',('fulltext',)).fetchone()
        budget_ok=not budget or budget['window_start']!=budget['today'] or budget['used']<budget['daily_limit']
        cache={}
        for row in rows:
            q=row['original_task'];counts['scanned']+=1
            if q['state'] in PROTECTED or _manual(conn,q['id']):counts['protected']+=1;continue
            if q['state'] not in ACTIVE|{'running'}:continue
            key=content_key(row['candidate_key'],row['version_label']) if row['candidate_kind']=='paper' and row['version_candidate']==q['payload'].get('candidate_id') else None
            if not key:counts['unknown_version']+=1;continue
            if key not in cache:
                parent=conn.execute('SELECT * FROM fulltext_content_parents WHERE content_key=%s',(key,)).fetchone()
                if not parent:
                    parent=conn.execute('''INSERT INTO fulltext_content_parents(content_key,parent_task_id,candidate_key,version_label,original_task)
                      VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING *''',
                      (key,q['id'],row['candidate_key'],row['version_label'],Jsonb(q))).fetchone()
                    if parent:counts['parents']+=1
                    else:parent=conn.execute('SELECT * FROM fulltext_content_parents WHERE content_key=%s',(key,)).fetchone()
                cache[key]=parent
            parent=cache[key];pid=parent['parent_task_id'];parent_ids.add(pid)
            if pid==q['id']:
                if q['state']=='budget_wait' and (q.get('error') or {}).get('code')=='daily_budget_wait' and budget_ok:
                    conn.execute("UPDATE pipeline_queue SET state='queued',next_run_at=now() WHERE id=%s AND state='budget_wait'",(pid,))
                continue
            if q['state']=='running':counts['running_skipped']+=1;continue
            parent_state=conn.execute('SELECT state FROM pipeline_queue WHERE id=%s',(pid,)).fetchone()
            if not parent_state or parent_state['state'] in PROTECTED or _manual(conn,pid):counts['protected']+=1;continue
            added=conn.execute('''INSERT INTO fulltext_content_equivalences(child_task_id,parent_task_id,content_key,source_metadata_version_id,original_task)
              VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING child_task_id''',
              (q['id'],pid,key,q['payload']['metadata_version_id'],Jsonb(q))).fetchone()
            if added:
                conn.execute("UPDATE pipeline_queue SET state='waiting_content',claimed_by=NULL WHERE id=%s",(q['id'],))
                conn.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'fulltext','same_version_content_wait','waiting_content',%s)",
                  (q['id'],Jsonb({'content_key':key,'parent_task_id':pid,'metadata_source_retained':True,'content_acquired':False})))
                counts['children']+=1
        if rows:cursor.update(last_created_at=rows[-1]['created_at'].isoformat(),last_id=rows[-1]['id'])
        for key,value in counts.items():cursor[key]=int(cursor.get(key,0))+value
        cursor['cutoff']=cutoff;cursor['source_tasks_deleted']=0;cursor['metadata_versions_deleted']=0
        done=len(rows)<limit
        # EOF remains dispatchable until the outside-transaction raw proof
        # sweep settles; interruption here cannot strand waiting children.
        conn.execute('''UPDATE pipeline_queue SET state='queued',cursor=%s,claimed_by=NULL,error=NULL,
          next_run_at=now(),completed_at=NULL WHERE id=%s''',(Jsonb(cursor),task['id']))
        conn.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'historical','fulltext_equivalence_batch',%s,%s)",
          (task['id'],'completed' if done else 'queued',Jsonb(dict(counts,cutoff=cutoff,not_a_fulltext_acquisition_completion=True))))
    committed_cursor=dict(cursor)
    # A parent may have completed before a later batch finds another duplicate.
    if parent_ids:
        for parent in store.rows("SELECT * FROM pipeline_queue WHERE id=ANY(%s) AND state='completed'",(sorted(parent_ids),)):
            ref=parent['cursor']
            if ref.get('artifact_id') and ref.get('version_id'):
                release_completed(parent,ref['artifact_id'],ref['version_id'])
    sweep=sweep_completed(cursor.get('last_release_parent_id',''))
    cursor['last_release_parent_id']=sweep['last_parent_id']
    cursor['last_release_sweep']=sweep
    pending=store.one("""SELECT count(*) n FROM fulltext_content_equivalences e
      JOIN pipeline_queue q ON q.id=e.child_task_id WHERE e.released_at IS NULL AND q.state='waiting_content'""")['n']
    cursor['pending_content_children']=pending
    cursor['phase']='grouping' if not done else 'waiting_for_verified_parent_content' if pending else 'completed'
    state='completed' if done and not pending else 'queued'
    with store.connection() as conn:
        conn.execute('''UPDATE pipeline_queue SET state=%s,cursor=%s,next_run_at=now()+(%s*interval '1 second'),
          completed_at=CASE WHEN %s='completed' THEN now() ELSE NULL END WHERE id=%s
          AND state NOT IN ('paused','cancelled','canceled') AND cursor=%s''',
          (state,Jsonb(cursor),60 if done and pending else 0,state,task['id'],Jsonb(committed_cursor)))
    return {'state':state,'grouping_complete':done,'batch':counts,'cursor':cursor}


def sweep_completed(after='',limit=25):
    """Rotate through completed parents, including >1000-equivalent groups.

    A corrupt or unavailable raw file remains a reported blocker and cannot
    prevent later parent groups from being considered on the next dispatch.
    """
    sql="""SELECT q.* FROM fulltext_content_parents p JOIN pipeline_queue q ON q.id=p.parent_task_id
      WHERE q.state='completed' AND q.id>%s AND EXISTS(SELECT 1 FROM fulltext_content_equivalences e
      JOIN pipeline_queue child ON child.id=e.child_task_id WHERE e.parent_task_id=q.id
      AND e.released_at IS NULL AND child.state='waiting_content') ORDER BY q.id LIMIT %s"""
    rows=store.rows(sql,(after,limit))
    if not rows and after:rows=store.rows(sql,('',limit))
    released=0;blocked=[]
    for parent in rows:
        reference=parent['cursor']
        result=release_completed(parent,reference.get('artifact_id'),reference.get('version_id'))
        released+=result['released']
        if not result.get('verified'):blocked.append({'parent_task_id':parent['id'],'reason':result.get('reason')})
    return {'released':released,'checked_parents':len(rows),'blocked_parents':blocked,
            'last_parent_id':rows[-1]['id'] if rows else ''}


def release_completed(parent_task,artifact_id,artifact_version_id):
    """Release at most1000 children per call only after exact raw-content proof."""
    pid=parent_task['id'];group=store.one('SELECT * FROM fulltext_content_parents WHERE parent_task_id=%s',(pid,))
    if not group:return {'released':0,'reason':'not_an_equivalence_parent'}
    parent=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(pid,))
    if not parent or parent['state']!='completed':return {'released':0,'reason':'parent_not_completed'}
    version=store.one('''SELECT v.id,v.artifact_id,v.version,v.raw_sha256,v.document
      FROM artifact_versions v JOIN research_artifacts a ON a.id=v.artifact_id WHERE v.id=%s AND a.id=%s AND a.artifact_key=%s''',
      (artifact_version_id,artifact_id,group['candidate_key']))
    if not version:return {'released':0,'reason':'artifact_identity_mismatch'}
    doc=version['document'];path=stored_path(doc.get('raw_path') or '')
    if (version['version']!=group['version_label'] or doc.get('artifact_key')!=group['candidate_key']
        or doc.get('content_status')!='fulltext_acquired' or not doc.get('sections')
        or doc.get('coverage',{}).get('truncated') is True):return {'released':0,'reason':'exact_fulltext_not_verified'}
    if not acquisition.allowed_raw_path(path) or not path.is_file():return {'released':0,'reason':'source_raw_file_unavailable'}
    rawsha=hashlib.sha256(path.read_bytes()).hexdigest()
    if rawsha!=version['raw_sha256'] or rawsha!=doc.get('raw_sha256'):return {'released':0,'reason':'raw_sha256_mismatch'}
    proof={'artifact_id':artifact_id,'version_id':artifact_version_id,'raw_sha256':rawsha,
      'source_url':doc['source_url'],'content_key':group['content_key'],'parent_task_id':pid,
      'reused_same_content_version':True,'network_requests':0,'deep_analysis_complete':False}
    released=0
    with store.connection() as conn:
        # FK references from the coalescer need KEY SHARE on this parent. A
        # stronger FOR UPDATE lock here can deadlock against its child locks.
        live=conn.execute('SELECT state FROM pipeline_queue WHERE id=%s FOR NO KEY UPDATE',(pid,)).fetchone()
        if not live or live['state']!='completed':return {'released':0,'reason':'parent_state_changed'}
        if _manual(conn,pid):return {'released':0,'reason':'parent_manually_stopped'}
        children=conn.execute('''SELECT e.child_task_id,e.source_metadata_version_id FROM fulltext_content_equivalences e
          JOIN pipeline_queue q ON q.id=e.child_task_id WHERE e.parent_task_id=%s AND e.released_at IS NULL
          AND q.state='waiting_content' ORDER BY e.child_task_id LIMIT 1000 FOR UPDATE OF q,e''',(pid,)).fetchall()
        for child in children:
            if _manual(conn,child['child_task_id']):continue
            child_proof=dict(proof,metadata_version_id=child['source_metadata_version_id'])
            conn.execute("UPDATE pipeline_queue SET state='completed',cursor=%s,error=NULL,claimed_by=NULL,completed_at=now() WHERE id=%s AND state='waiting_content'",(Jsonb(child_proof),child['child_task_id']))
            conn.execute('UPDATE fulltext_content_equivalences SET released_at=now(),reuse_evidence=%s WHERE child_task_id=%s',(Jsonb(child_proof),child['child_task_id']))
            conn.execute("UPDATE research_jobs SET status='completed',stage='same_version_content_reuse',last_success_at=now() WHERE id=%s AND status NOT IN ('paused','cancelled','canceled') AND requested_action IS NULL",(child['child_task_id'],))
            conn.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'fulltext','same_version_content_verified','completed',%s)",(child['child_task_id'],Jsonb(child_proof)))
            released+=1
        conn.execute('''UPDATE fulltext_content_parents SET artifact_id=%s,artifact_version_id=%s,
          verified_raw_sha256=%s,verified_at=now() WHERE content_key=%s''',(artifact_id,artifact_version_id,rawsha,group['content_key']))
    return {'released':released,'verified':True,'content_key':group['content_key']}
