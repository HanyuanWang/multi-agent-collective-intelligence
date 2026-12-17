"""Atomic budget reservations; reservation is a planning limit, not provider hard cap."""
import uuid

def reserve(conn,job_id,author_id,step,fingerprint,provider,model,reserved_tokens):
    if reserved_tokens<=0:raise ValueError('Positive reservation required')
    job=conn.execute('SELECT * FROM weekly_scholar_jobs WHERE job_id=%s FOR UPDATE',(job_id,)).fetchone()
    if not job:raise ValueError('Unknown job')
    old=conn.execute('''SELECT c.* FROM weekly_scholar_model_calls c WHERE c.job_id=%s AND c.author_id=%s AND c.step=%s AND c.request_fingerprint=%s ORDER BY c.attempt_no DESC LIMIT 1''',(job_id,author_id,step,fingerprint)).fetchone()
    if old and old['status']=='usage_unknown':
        isolated=conn.execute('SELECT 1 FROM weekly_model_call_isolations WHERE call_id=%s',(old['call_id'],)).fetchone()
        if not isolated:return old,False
    attempt=(old['attempt_no']+1) if old and old['status']=='usage_unknown' else 1
    if old and old['status']!='usage_unknown':return old,False
    if job['status']!='running' or job['requested_action']=='pause':raise RuntimeError('Job not running')
    if conn.execute("SELECT 1 FROM weekly_scholar_model_calls WHERE job_id=%s AND status='usage_unknown' AND NOT EXISTS (SELECT 1 FROM weekly_model_call_isolations i WHERE i.call_id=weekly_scholar_model_calls.call_id) LIMIT 1",(job_id,)).fetchone():raise RuntimeError('Usage reconciliation required')
    if job['tokens_used']+job['tokens_reserved']+reserved_tokens>job['token_budget']:raise RuntimeError('Token budget exhausted')
    row=conn.execute('''INSERT INTO weekly_scholar_model_calls(call_id,job_id,author_id,step,request_fingerprint,provider,model,status,reserved_tokens,attempt_no) VALUES(%s,%s,%s,%s,%s,%s,%s,'reserved',%s,%s) RETURNING *''',(uuid.uuid4(),job_id,author_id,step,fingerprint,provider,model,reserved_tokens,attempt)).fetchone()
    conn.execute('UPDATE weekly_scholar_jobs SET tokens_reserved=tokens_reserved+%s,updated_at=now() WHERE job_id=%s',(reserved_tokens,job_id));return row,True

def settle(conn,call_id,usage,result_reference=None,succeeded=True):
    ref=conn.execute('SELECT job_id FROM weekly_scholar_model_calls WHERE call_id=%s',(call_id,)).fetchone()
    if not ref:raise ValueError('Unknown call')
    conn.execute('SELECT job_id FROM weekly_scholar_jobs WHERE job_id=%s FOR UPDATE',(ref['job_id'],))
    call=conn.execute('SELECT * FROM weekly_scholar_model_calls WHERE call_id=%s FOR UPDATE',(call_id,)).fetchone()
    if call['status'] not in {'reserved','running'}:return call
    inp,out=usage.get('input_tokens'),usage.get('output_tokens')
    known=all(isinstance(v,int) and not isinstance(v,bool) and v>=0 for v in [inp,out])
    partial_in,partial_out=usage.get('reported_partial_input_tokens'),usage.get('reported_partial_output_tokens')
    partial=not known and all(isinstance(v,int) and not isinstance(v,bool) and v>=0 for v in [partial_in,partial_out])
    recorded_in=inp if known else partial_in if partial else None
    recorded_out=out if known else partial_out if partial else None
    recorded_total=(recorded_in or 0)+(recorded_out or 0)
    status=('succeeded' if succeeded else 'failed') if known else 'usage_unknown'
    source='not_started' if usage.get('usage_source')=='not_started' else 'codex_jsonl_partial' if partial else 'codex_jsonl'
    row=conn.execute('''UPDATE weekly_scholar_model_calls SET status=%s,input_tokens=%s,output_tokens=%s,usage_source=%s,result_reference=%s,finished_at=now() WHERE call_id=%s RETURNING *''',(status,recorded_in,recorded_out,source,result_reference,call_id)).fetchone()
    conn.execute('''UPDATE weekly_scholar_jobs SET tokens_reserved=tokens_reserved-%s,tokens_used=tokens_used+%s,status=CASE WHEN %s OR tokens_used+%s>=token_budget THEN 'paused' ELSE status END,updated_at=now() WHERE job_id=%s''',(call['reserved_tokens'],recorded_total,not known,recorded_total,call['job_id']))
    return row
