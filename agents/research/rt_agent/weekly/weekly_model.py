"""Durable, serial Codex request wrapper with idempotency and real usage."""
import hashlib,json
from pathlib import Path
from .weekly_budget import reserve,settle
from .codex_executor import execute_codex
from .http_model_provider import execute_http

def invoke(connection,job,item,step,prompt,schema,config,should_pause):
    provider=config.get('model_provider','codex_chatgpt')
    if provider not in {'codex_chatgpt','openai_compatible'}:raise ValueError('Unsupported weekly model provider')
    fingerprint=hashlib.sha256(json.dumps({'prompt':prompt,'schema':schema,'provider':provider,'model':config.get('model','local_configured'),'web_search':config.get('web_search',True)},sort_keys=True).encode()).hexdigest()
    with connection() as c:
        cached=c.execute('SELECT * FROM weekly_scholar_model_calls WHERE job_id=%s AND author_id=%s AND step=%s AND request_fingerprint=%s ORDER BY attempt_no DESC LIMIT 1',
          (job['job_id'],item['author_id'],step,fingerprint)).fetchone()
    if cached:
        if cached['status']=='succeeded' and cached.get('result_reference'):
            record=json.loads(Path(cached['result_reference']).read_text('utf-8'))
            return {**record['result'],'_provider_call_id':str(cached['call_id']),'_provider_result_reference':cached['result_reference']}
        if cached['status']=='usage_unknown':
            with connection() as review_conn:
                isolated=review_conn.execute('SELECT 1 FROM weekly_model_call_isolations WHERE call_id=%s',(cached['call_id'],)).fetchone()
            if not isolated:raise RuntimeError('Existing provider request needs reconciliation; no repeat: '+str(cached['call_id']))
        else:raise RuntimeError('Existing provider request needs reconciliation; no repeat: '+str(cached['call_id']))
    if (job.get('config') or {}).get('no_new_model_calls'):
        raise RuntimeError('This batch forbids new model calls; preserve checkpoint for source review')
    if not config.get('model_calls_enabled',False):
        raise RuntimeError('New model calls disabled; existing successful results remain reusable')
    with connection() as c:
        call,new=reserve(c,job['job_id'],item['author_id'],step,fingerprint,provider,config.get('model','local_configured'),config.get('reservation_tokens',8000))
    run_dir=Path(config['runs_dir'])/str(job['job_id'])/str(call['call_id'])
    if not new:
        if call['status']=='succeeded' and call.get('result_reference'):
            record=json.loads(Path(call['result_reference']).read_text('utf-8'))
            return {**record['result'],'_provider_call_id':str(call['call_id']),'_provider_result_reference':str(run_dir/'completion.json')}
        # Never blindly rerun a request which may already have consumed quota.
        raise RuntimeError('Existing model request requires reconciliation: '+str(call['call_id']))
    with connection() as c:
        c.execute("UPDATE weekly_scholar_model_calls SET status='running' WHERE call_id=%s AND status='reserved'",(call['call_id'],))
    try:
        if provider=='openai_compatible':
            record=execute_http(prompt,schema,run_dir,config,should_pause)
        else:
            record=execute_codex(config['executable'],config['workdir'],prompt,schema,run_dir,
              should_pause=should_pause,timeout_seconds=config.get('timeout_seconds',240),quota_path=config['quota_path'],web_search=config.get('web_search',True),model=config.get('model'),model_catalog_path=config.get('model_catalog_path'),token_budget=call['reserved_tokens'])
    except Exception:
        with connection() as c:settle(c,call['call_id'],{},str(run_dir/'completion.json'),False)
        raise
    if record['status']=='paused_before_call':
        # No process was started, so zero usage here is observed rather than guessed.
        record['usage']={'input_tokens':0,'output_tokens':0,'usage_source':'not_started'}
    with connection() as c:
        settle(c,call['call_id'],record['usage'],str(run_dir/'completion.json'),record['status']=='succeeded')
    if record['status']!='succeeded':raise RuntimeError('Model request did not complete: '+str(record.get('reason') or record['status']))
    return {**record['result'],'_provider_call_id':str(call['call_id']),'_provider_result_reference':str(run_dir/'completion.json')}

def reconcile_completed(connection,call_id,runs_dir):
    """Recover a finished durable result without making any model request."""
    with connection() as c:
        call=c.execute('SELECT * FROM weekly_scholar_model_calls WHERE call_id=%s',(call_id,)).fetchone()
        if not call:raise ValueError('Unknown call')
        root=Path(runs_dir).resolve()
        result=(root/str(call['job_id'])/str(call['call_id'])/'completion.json').resolve()
        if not result.is_relative_to(root):raise ValueError('Invalid result location')
        if not result.is_file():return {'reconciled':False,'reason':'No completed result; usage must remain unknown'}
        record=json.loads(result.read_text('utf-8'))
        if call['status'] not in {'running','reserved'}:return {'reconciled':False,'reason':'Already settled or requires manual usage review'}
        settled=settle(c,call_id,record.get('usage') or {},str(result),record.get('status')=='succeeded')
        return {'reconciled':True,'status':settled['status']}
