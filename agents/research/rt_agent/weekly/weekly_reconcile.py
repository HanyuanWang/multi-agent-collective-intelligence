"""Finish an offline source review without unpausing a costly/uncertain batch."""
from datetime import datetime,timezone
from psycopg.types.json import Jsonb
from .weekly_execution import save_step,finish_person

def reconcile_founder(conn,job_id,author_id,company_receipt,review):
    job=conn.execute('SELECT * FROM weekly_scholar_jobs WHERE job_id=%s FOR UPDATE',(job_id,)).fetchone()
    if not job or job['status']!='paused':raise ValueError('Offline reconciliation requires a paused batch')
    item=conn.execute('SELECT * FROM weekly_scholar_items WHERE job_id=%s AND author_id=%s FOR UPDATE',(job_id,author_id)).fetchone()
    if not item:raise ValueError('Person missing')
    if item['status'] in {'completed','completed_with_gaps'}:return {'changed':False,'status':item['status']}
    if item['current_step']!='startup':raise ValueError('Earlier per-person steps must be completed first')
    receipt=item['checkpoint'].get('startup_investigation_pending_review') or {}
    if not receipt.get('search_receipts'):raise ValueError('Actual startup search receipts missing')
    if str(review['author_id'])!=str(author_id):raise ValueError('Review author mismatch')
    ids=company_receipt.get('company_ids') or []
    rows=conn.execute('''SELECT company_id,evidence_id FROM confirmed_research_startup_relationships
       WHERE author_id=%s AND company_id=ANY(%s)''',(author_id,ids)).fetchall()
    if set(ids)!={r['company_id'] for r in rows} or not rows:raise ValueError('Confirmed company rows missing')
    if not set(company_receipt.get('relationship_evidence_ids') or [])<={str(r['evidence_id']) for r in rows}:
        raise ValueError('Relationship evidence mismatch')
    # The temporary lease exists only inside this locked transaction. It is
    # never visible to a worker and is restored before commit. No model runs.
    owner='offline-reviewed-evidence'
    conn.execute("UPDATE weekly_scholar_jobs SET status='running',requested_action=NULL,lease_owner=%s,lease_expires_at=now()+interval '1 minute' WHERE job_id=%s",(owner,job_id))
    conn.execute("UPDATE weekly_scholar_items SET status='running' WHERE job_id=%s AND author_id=%s",(job_id,author_id))
    startup={'status':'FOUNDER_CONFIRMED','completed_at':datetime.now(timezone.utc).isoformat(),
      'search_receipts':receipt['search_receipts'],'review':review,'source_mode':'saved_search_plus_official_source_review',
      'additional_model_calls':0,'parent_chat_usage':'not available from application provider ledger'}
    save_step(conn,job_id,author_id,owner,'startup',startup)
    save_step(conn,job_id,author_id,owner,'company_saved',company_receipt)
    status=finish_person(conn,job_id,author_id,owner)
    conn.execute('''UPDATE weekly_scholar_jobs SET status=%s,requested_action=%s,lease_owner=%s,lease_expires_at=%s,
       current_author_id=%s,current_step=%s,updated_at=now() WHERE job_id=%s''',
       (job['status'],job['requested_action'],job['lease_owner'],job['lease_expires_at'],job['current_author_id'],job['current_step'],job_id))
    conn.execute("INSERT INTO weekly_scholar_events(job_id,author_id,step,event_type,details) VALUES(%s,%s,'done','offline_review_completed',%s)",
       (job_id,author_id,Jsonb({'status':status,'job_remains_paused':True,'model_call_repeated':False,'company_ids':ids})))
    return {'changed':True,'status':status,'job_status':'paused'}

def reconcile_negative_search(conn,call_id):
    """Commit an already completed empty search without rerunning an over-budget model."""
    import json
    from pathlib import Path
    from .weekly_search_receipts import search_receipts
    call=conn.execute('SELECT * FROM weekly_scholar_model_calls WHERE call_id=%s',(call_id,)).fetchone()
    if not call or call['status']!='succeeded' or call['step']!='startup':raise ValueError('Successful startup provider receipt required')
    record=json.loads(Path(call['result_reference']).read_text('utf-8'))
    result=record.get('result') or {};jid=call['job_id'];aid=call['author_id']
    if record.get('status')!='succeeded' or result.get('author_id')!=str(aid) or result.get('search_status')!='SEARCH_COMPLETED' or result.get('findings')!=[]:
        raise ValueError('Not an empty, completed actual search for this person')
    receipts=search_receipts(record['log_path'])
    if not receipts:raise ValueError('Actual search events missing')
    job=conn.execute('SELECT * FROM weekly_scholar_jobs WHERE job_id=%s FOR UPDATE',(jid,)).fetchone()
    if job['status']!='paused':raise ValueError('Paused job required')
    item=conn.execute('SELECT * FROM weekly_scholar_items WHERE job_id=%s AND author_id=%s FOR UPDATE',(jid,aid)).fetchone()
    if item['status'] in {'completed','completed_with_gaps'}:return {'changed':False,'status':item['status']}
    if item['current_step']!='startup':raise ValueError('Earlier author steps must be saved')
    if conn.execute('SELECT 1 FROM confirmed_research_startup_relationships WHERE author_id=%s LIMIT 1',(aid,)).fetchone():
        raise ValueError('An existing confirmed company must not be erased by an empty new search')
    owner='offline-finished-provider-result'
    conn.execute("UPDATE weekly_scholar_jobs SET status='running',requested_action=NULL,lease_owner=%s,lease_expires_at=now()+interval '1 minute' WHERE job_id=%s",(owner,jid))
    conn.execute("UPDATE weekly_scholar_items SET status='running' WHERE job_id=%s AND author_id=%s",(jid,aid))
    startup={'status':'NO_STARTUP_EVIDENCE','completed_at':call['finished_at'].isoformat(),'search_receipts':receipts,
     'findings':[],'limitations':result['limitations'],'provider_call_id':str(call_id),
     'negative_result_scope':'本次限定检索未发现可确认的创业关系，不代表确定未创业。'}
    save_step(conn,jid,aid,owner,'startup',startup)
    save_step(conn,jid,aid,owner,'company_saved',{'status':'not_applicable','company_ids':[],'created_company_ids':[],
     'updated_company_ids':[],'relationship_evidence_ids':[],'saved_at':datetime.now(timezone.utc).isoformat()})
    status=finish_person(conn,jid,aid,owner)
    conn.execute('''UPDATE weekly_scholar_jobs SET status=%s,requested_action=%s,lease_owner=%s,lease_expires_at=%s,
      current_author_id=%s,current_step=%s,updated_at=now() WHERE job_id=%s''',
      (job['status'],job['requested_action'],job['lease_owner'],job['lease_expires_at'],job['current_author_id'],job['current_step'],jid))
    conn.execute("INSERT INTO weekly_scholar_events(job_id,author_id,step,event_type,details) VALUES(%s,%s,'done','completed_provider_result_recovered',%s)",
      (jid,aid,Jsonb({'provider_call_id':str(call_id),'model_calls_added':0,'status':status,'budget_pause_retained':True})))
    return {'changed':True,'status':status,'author_id':str(aid),'startup_status':'NO_STARTUP_EVIDENCE','new_companies':0}

def reconcile_reviewed_search(conn,jid,aid,review):
    """Save an actual chat-assisted search without launching or unpausing a worker.

    This is explicitly not proof of autonomous adapter execution. Founder
    admissions use the separate company evidence/review path.
    """
    if str(review.get('author_id'))!=str(aid) or review.get('mode')!='chat_assisted_source_review':
        raise ValueError('Explicit person and review mode required')
    if review.get('status') not in {'NO_STARTUP_EVIDENCE','STARTUP_RELATED','STARTUP_CANDIDATE','IDENTITY_UNCERTAIN'}:
        raise ValueError('Founder confirmation requires company admission')
    receipts=review.get('search_receipts') or []
    if not receipts or not review.get('completed_at') or not review.get('limitations'):
        raise ValueError('Actual search and limitations required')
    if not all(r.get('query') and r.get('provider') and r.get('searched_at') and r.get('source_urls') for r in receipts):
        raise ValueError('Incomplete search provenance')
    job=conn.execute('SELECT * FROM weekly_scholar_jobs WHERE job_id=%s FOR UPDATE',(jid,)).fetchone()
    item=conn.execute('SELECT * FROM weekly_scholar_items WHERE job_id=%s AND author_id=%s FOR UPDATE',(jid,aid)).fetchone()
    if not job or job['status']!='paused' or not item:raise ValueError('Paused existing batch required')
    if item['status'] in {'completed','completed_with_gaps'}:return {'changed':False,'status':item['status']}
    if item['current_step']!='startup':raise ValueError('Earlier steps must be saved')
    if conn.execute('SELECT 1 FROM confirmed_research_startup_relationships WHERE author_id=%s LIMIT 1',(aid,)).fetchone():
        raise ValueError('Do not replace a confirmed company with an inconclusive search')
    prior=conn.execute("SELECT author_id FROM weekly_scholar_items WHERE job_id=%s AND ordinal<%s AND status NOT IN ('completed','completed_with_gaps') LIMIT 1",(jid,item['ordinal'])).fetchone()
    if prior:raise ValueError('Earlier person is unfinished')
    owner='chat-assisted-source-review'
    conn.execute("UPDATE weekly_scholar_jobs SET status='running',requested_action=NULL,lease_owner=%s,lease_expires_at=now()+interval '1 minute' WHERE job_id=%s",(owner,jid))
    conn.execute("UPDATE weekly_scholar_items SET status='running' WHERE job_id=%s AND author_id=%s",(jid,aid))
    save_step(conn,jid,aid,owner,'startup',review)
    company={'status':'pending_review' if review['status'] in {'STARTUP_CANDIDATE','IDENTITY_UNCERTAIN'} else 'not_applicable',
      'company_ids':[],'created_company_ids':[],'updated_company_ids':[], 'relationship_evidence_ids':[],
      'saved_at':datetime.now(timezone.utc).isoformat()}
    save_step(conn,jid,aid,owner,'company_saved',company)
    result=finish_person(conn,jid,aid,owner)
    conn.execute('''UPDATE weekly_scholar_jobs SET status=%s,requested_action=%s,lease_owner=%s,lease_expires_at=%s,
      current_author_id=%s,current_step=%s,updated_at=now() WHERE job_id=%s''',
      (job['status'],job['requested_action'],job['lease_owner'],job['lease_expires_at'],job['current_author_id'],job['current_step'],jid))
    conn.execute("INSERT INTO weekly_scholar_events(job_id,author_id,step,event_type,details) VALUES(%s,%s,'done','chat_assisted_review_saved',%s)",
      (jid,aid,Jsonb({'status':result,'model_calls_added':0,'autonomous_acceptance':False,'parent_chat_tokens':'unavailable in application ledger'})))
    return {'changed':True,'status':result,'startup_status':review['status'],'new_companies':0,'mode':review['mode']}
