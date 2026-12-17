"""Persistent weekly batch operations. Existing author identities are mandatory."""
import uuid
from psycopg.types.json import Jsonb

def create_job(conn,batch_key,target=20,token_budget=40000,config=None):
    if not batch_key or not 1<=target<=20 or token_budget<=0:raise ValueError('Invalid batch parameters')
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('weekly-scholar-create'))")
    old=conn.execute('SELECT * FROM weekly_scholar_jobs WHERE batch_key=%s',(batch_key,)).fetchone()
    if old:return old,False
    active=conn.execute("SELECT * FROM weekly_scholar_jobs WHERE status IN ('queued','running','retry_wait','paused') ORDER BY created_at LIMIT 1").fetchone()
    if active:return active,False
    job=conn.execute('INSERT INTO weekly_scholar_jobs(job_id,batch_key,target_count,token_budget,config) VALUES(%s,%s,%s,%s,%s) RETURNING *',(uuid.uuid4(),batch_key,target,token_budget,Jsonb(config or {}))).fetchone()
    conn.execute("INSERT INTO weekly_scholar_events(job_id,step,event_type,details) VALUES(%s,'selection','created',%s)",(job['job_id'],Jsonb({'target':target,'token_budget':token_budget})))
    return job,True

def add_candidates(conn,job_id,candidates):
    job=conn.execute('SELECT * FROM weekly_scholar_jobs WHERE job_id=%s FOR UPDATE',(job_id,)).fetchone()
    if not job:raise ValueError('Unknown job')
    existing=conn.execute('SELECT author_id,ordinal FROM weekly_scholar_items WHERE job_id=%s ORDER BY ordinal',(job_id,)).fetchall()
    seen={str(row['author_id']) for row in existing}
    additions=[]
    for item in candidates:
        key=str(item['author_id'])
        if key not in seen:
            seen.add(key)
            additions.append(item)
    if len(existing)+len(additions)>job['target_count']:raise ValueError('Too many candidates')
    if additions and job['status'] in {'completed','completed_with_gaps'}:raise ValueError('Batch is already complete')
    next_ordinal=max((row['ordinal'] for row in existing),default=0)+1
    for ordinal,item in enumerate(additions,next_ordinal):
        conn.execute('''INSERT INTO weekly_scholar_items(job_id,author_id,ordinal,paper_id,formal_publication_date,selection_evidence,checkpoint)
          VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(job_id,author_id) DO NOTHING''',(job_id,item['author_id'],ordinal,item['paper_id'],item['formal_publication_date'],Jsonb(item),Jsonb(item.get('resume_checkpoint') or {})))

def control(conn,job_id,action):
    if action not in {'pause','resume'}:raise ValueError('Invalid action')
    row=conn.execute('SELECT * FROM weekly_scholar_jobs WHERE job_id=%s FOR UPDATE',(job_id,)).fetchone()
    if not row:raise ValueError('Unknown job')
    if row['status'] in {'completed','completed_with_gaps'}:return row
    status='paused' if action=='pause' else 'queued'
    # Running process observes requested_action before each next external operation.
    if row['status']=='running':status='running'
    return conn.execute('UPDATE weekly_scholar_jobs SET status=%s,requested_action=%s,updated_at=now() WHERE job_id=%s RETURNING *',(status,action,job_id)).fetchone()
