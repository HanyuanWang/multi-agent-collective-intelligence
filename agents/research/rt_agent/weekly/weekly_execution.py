"""Transactional leases and per-person checkpoints for the weekly worker.

Callers commit before external I/O. Expired calls with uncertain usage require
review rather than automatically issuing another model request.
"""
from psycopg.types.json import Jsonb

STEPS=('identity','results','scoring','profile_saved','startup','company_saved','done')
DIMENSIONS={'research_output','research_impact','originality','engineering','education','commercialization'}
STARTUP_STATUSES={'FOUNDER_CONFIRMED','STARTUP_RELATED','STARTUP_CANDIDATE','NO_STARTUP_EVIDENCE','IDENTITY_UNCERTAIN'}

def claim(conn, owner, lease_seconds=300):
    if not owner or not 30 <= lease_seconds <= 1800:
        raise ValueError('Invalid worker lease')
    job=conn.execute("""SELECT * FROM weekly_scholar_jobs
      WHERE status IN ('queued','running','retry_wait')
      AND (lease_expires_at IS NULL OR lease_expires_at<now())
      ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1""").fetchone()
    if not job:return None
    jid=job['job_id']
    uncertain=conn.execute("""SELECT 1 FROM weekly_scholar_model_calls
      WHERE job_id=%s AND (status IN ('reserved','running') OR (status='usage_unknown' AND NOT EXISTS (SELECT 1 FROM weekly_model_call_isolations i WHERE i.call_id=weekly_scholar_model_calls.call_id))) LIMIT 1""",(jid,)).fetchone()
    if job['requested_action']=='pause' or uncertain:
        reason='unsettled_model_call' if uncertain else 'pause_requested'
        conn.execute("UPDATE weekly_scholar_jobs SET status='paused',lease_owner=NULL,lease_expires_at=NULL,error=%s,updated_at=now() WHERE job_id=%s",(Jsonb({'reason':reason}),jid))
        return None
    return conn.execute("""UPDATE weekly_scholar_jobs SET status='running',requested_action=NULL,
      lease_owner=%s,lease_expires_at=now()+(%s * interval '1 second'),updated_at=now()
      WHERE job_id=%s RETURNING *""",(owner,lease_seconds,jid)).fetchone()

def owned_job(conn,jid,owner):
    row=conn.execute('SELECT *,lease_expires_at>now() AS lease_valid FROM weekly_scholar_jobs WHERE job_id=%s FOR UPDATE',(jid,)).fetchone()
    if not row or row['status']!='running' or row['lease_owner']!=owner or not row['lease_valid']:
        raise RuntimeError('Worker no longer owns active lease')
    if row['requested_action']=='pause':raise RuntimeError('Pause requested')
    return row

def next_person(conn,jid,owner):
    owned_job(conn,jid,owner)
    # Never skip a failed/incomplete person to start a later one silently.
    item=conn.execute("""SELECT * FROM weekly_scholar_items WHERE job_id=%s
      AND status NOT IN ('completed','completed_with_gaps') ORDER BY ordinal LIMIT 1 FOR UPDATE""",(jid,)).fetchone()
    if not item:return None
    conn.execute("UPDATE weekly_scholar_items SET status='running',attempts=attempts+CASE WHEN status='running' THEN 0 ELSE 1 END,updated_at=now() WHERE job_id=%s AND author_id=%s",(jid,item['author_id']))
    conn.execute('UPDATE weekly_scholar_jobs SET current_author_id=%s,current_step=%s,updated_at=now() WHERE job_id=%s',(item['author_id'],item['current_step'],jid))
    return item

def save_step(conn,jid,aid,owner,step,result,lease_seconds=300):
    owned_job(conn,jid,owner)
    if step not in STEPS[:-1]:raise ValueError('Invalid checkpoint step')
    item=conn.execute('SELECT * FROM weekly_scholar_items WHERE job_id=%s AND author_id=%s FOR UPDATE',(jid,aid)).fetchone()
    if not item or item['status']!='running' or item['current_step']!=step:raise ValueError('Out-of-order checkpoint')
    if step=='startup':
        if result.get('status') not in STARTUP_STATUSES or not result.get('completed_at') or not result.get('search_receipts'):
            raise ValueError('Startup completion requires actual search receipts')
        interim='STARTUP_CANDIDATE' if result['status']=='FOUNDER_CONFIRMED' else result['status']
        conn.execute('UPDATE weekly_scholar_items SET startup_search_completed_at=%s,startup_status=%s WHERE job_id=%s AND author_id=%s',
          (result['completed_at'],interim,jid,aid))
    nxt=STEPS[STEPS.index(step)+1]
    conn.execute("UPDATE weekly_scholar_items SET checkpoint=(checkpoint - 'pending_step') || %s,current_step=%s,updated_at=now() WHERE job_id=%s AND author_id=%s",(Jsonb({step:result}),nxt,jid,aid))
    conn.execute("UPDATE weekly_scholar_jobs SET current_step=%s,lease_expires_at=now()+(%s * interval '1 second'),updated_at=now() WHERE job_id=%s",(nxt,lease_seconds,jid))
    conn.execute("INSERT INTO weekly_scholar_events(job_id,author_id,step,event_type,details) VALUES(%s,%s,%s,'checkpoint',%s)",(jid,aid,step,Jsonb({'next_step':nxt})))

def finish_person(conn,jid,aid,owner):
    """Validate saved step receipts; this never substitutes for writing profiles."""
    owned_job(conn,jid,owner)
    item=conn.execute('SELECT * FROM weekly_scholar_items WHERE job_id=%s AND author_id=%s FOR UPDATE',(jid,aid)).fetchone()
    if not item or item['current_step']!='done' or item['status']!='running':
        raise ValueError('All ordered steps must be checkpointed')
    cp=item['checkpoint']
    if not all(step in cp for step in STEPS[:-1]):raise ValueError('Missing step receipt')
    profile=cp['profile_saved'];startup=cp['startup'];company=cp['company_saved']
    scores=cp['scoring'].get('dimensions',{})
    if str(profile.get('author_id'))!=str(aid) or not profile.get('saved_at'):
        raise ValueError('Missing profile persistence receipt')
    if set(scores)!=DIMENSIONS:raise ValueError('Every dimension must have a score or an explicit gap')
    gaps=[]
    for name,metric in scores.items():
        status=metric.get('score_status');score=metric.get('score')
        if status=='INSUFFICIENT_EVIDENCE':
            if score is not None or not metric.get('missing_reason'):raise ValueError('Missing score requires null and reason')
            gaps.append(name)
        elif status=='SCORED':
            if isinstance(score,bool) or not isinstance(score,(float,int)) or not 0<=score<=100:
                raise ValueError('Invalid score')
            if not all(metric.get(k) for k in ('supporting_evidence','scoring_method','scoring_version','evaluated_at')):
                raise ValueError('Score lacks provenance')
        else:raise ValueError('Unknown score status')
    if startup.get('status') not in STARTUP_STATUSES or not startup.get('completed_at') or not startup.get('search_receipts'):
        raise ValueError('Startup search must actually run and record receipts')
    if company.get('status') not in {'linked','not_applicable','pending_review'}:
        raise ValueError('Company step unresolved')
    if startup['status']=='FOUNDER_CONFIRMED' and (company['status']!='linked' or not company.get('company_ids') or not company.get('relationship_evidence_ids')):
        raise ValueError('Confirmed founder requires saved company relationship')
    if startup['status'] in {'STARTUP_CANDIDATE','IDENTITY_UNCERTAIN'} or company['status']=='pending_review':gaps.append('startup')
    from .weekly_freshness import save_completion_fingerprint
    save_completion_fingerprint(conn,jid,aid)
    status='completed_with_gaps' if gaps else 'completed'
    conn.execute("""UPDATE weekly_scholar_items SET status=%s,score_status=%s,startup_status=%s,
      startup_search_completed_at=%s,completed_at=now(),updated_at=now() WHERE job_id=%s AND author_id=%s""",
      (status,Jsonb(scores),startup['status'],startup['completed_at'],jid,aid))
    conn.execute("INSERT INTO weekly_scholar_events(job_id,author_id,step,event_type,details) VALUES(%s,%s,'done',%s,%s)",(jid,aid,status,Jsonb({'missing_dimensions_or_relations':gaps})))
    return status

def finish_batch(conn,jid,owner,shortfall_reason=None):
    job=owned_job(conn,jid,owner)
    rows=conn.execute('SELECT status FROM weekly_scholar_items WHERE job_id=%s',(jid,)).fetchall()
    if any(r['status'] not in {'completed','completed_with_gaps'} for r in rows):
        raise ValueError('Batch still contains unfinished scholars')
    shortfall=job['target_count']-len(rows)
    if shortfall and not shortfall_reason:raise ValueError('Shortfall requires explicit explanation')
    if conn.execute("SELECT 1 FROM weekly_scholar_model_calls WHERE job_id=%s AND (status IN ('reserved','running') OR (status='usage_unknown' AND NOT EXISTS (SELECT 1 FROM weekly_model_call_isolations i WHERE i.call_id=weekly_scholar_model_calls.call_id))) LIMIT 1",(jid,)).fetchone():
        raise ValueError('Unsettled model usage prevents batch completion')
    state='completed_with_gaps' if shortfall or any(r['status']=='completed_with_gaps' for r in rows) else 'completed'
    details={'completed_people':len(rows),'shortfall':shortfall,'shortfall_reason':shortfall_reason}
    conn.execute("""UPDATE weekly_scholar_jobs SET status=%s,completed_at=now(),updated_at=now(),
      lease_owner=NULL,lease_expires_at=NULL,current_author_id=NULL,current_step='done' WHERE job_id=%s""",(state,jid))
    conn.execute("INSERT INTO weekly_scholar_events(job_id,step,event_type,details) VALUES(%s,'done',%s,%s)",(jid,state,Jsonb(details)))
    return details

def record_failure(conn,jid,owner,error_code,author_id=None):
    # Also accepts an explicit pause request so failure handling cannot strand a lease.
    job=conn.execute('SELECT * FROM weekly_scholar_jobs WHERE job_id=%s FOR UPDATE',(jid,)).fetchone()
    if not job or job['lease_owner']!=owner:return False
    details={'code':str(error_code)[:160]}
    if author_id:
        conn.execute("UPDATE weekly_scholar_items SET status='failed',error=%s,updated_at=now() WHERE job_id=%s AND author_id=%s AND status='running'",(Jsonb(details),jid,author_id))
    conn.execute("UPDATE weekly_scholar_jobs SET status='paused',error=%s,lease_owner=NULL,lease_expires_at=NULL,updated_at=now() WHERE job_id=%s",(Jsonb(details),jid))
    conn.execute("INSERT INTO weekly_scholar_events(job_id,author_id,step,event_type,details) VALUES(%s,%s,%s,'paused_after_failure',%s)",(jid,author_id,job['current_step'] or 'selection',Jsonb(details)))
    return True


def stash_step_result(conn,jid,aid,owner,step,result):
    """Save finished work even if its provider call just exhausted the budget.

    Does not advance the step, unpause the job, or authorize further I/O.
    """
    job=conn.execute('SELECT * FROM weekly_scholar_jobs WHERE job_id=%s FOR UPDATE',(jid,)).fetchone()
    if not job or job['lease_owner']!=owner or job['status'] not in {'running','paused'}:
        raise RuntimeError('Lease identity changed; do not write a competing result')
    item=conn.execute('SELECT * FROM weekly_scholar_items WHERE job_id=%s AND author_id=%s FOR UPDATE',(jid,aid)).fetchone()
    if not item or item['current_step']!=step or step not in STEPS[:-1]:raise ValueError('Step changed')
    conn.execute("UPDATE weekly_scholar_items SET checkpoint=checkpoint || %s,updated_at=now() WHERE job_id=%s AND author_id=%s",
      (Jsonb({'pending_step':{'step':step,'result':result}}),jid,aid))
    conn.execute("INSERT INTO weekly_scholar_events(job_id,author_id,step,event_type,details) VALUES(%s,%s,%s,'completed_step_preserved_while_paused',%s)",
      (jid,aid,step,Jsonb({'rerun_required':False,'job_unpaused':False})))
