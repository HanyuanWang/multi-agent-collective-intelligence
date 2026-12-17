"""Read-only channel/queue baseline. Never requests a WeRead endpoint or logs secrets."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import httpx
import wi_db as db

BJ=timezone(timedelta(hours=8))
SECRET_KEYS=re.compile(r'(?i)password|secret|authorization|cookie|token|skey|api.?key|credential')


def read_json(path,default=None):
    try:return json.loads(path.read_text('utf-8-sig'))
    except (OSError,ValueError):return {} if default is None else default


def redact(value):
    if isinstance(value,dict):
        return {str(k):('[REDACTED]' if SECRET_KEYS.search(str(k)) and str(k) not in ('credential_values_saved',) else redact(v)) for k,v in value.items()}
    if isinstance(value,list):return [redact(v) for v in value]
    if isinstance(value,str):
        value=re.sub(r'(?i)(Bearer\s+)[^\s"\']+',r'\1[REDACTED]',value)
        value=re.sub(r'(?i)((?:access.?token|refresh.?token|skey|api.?key|password|secret)\s*[:=]\s*)[^\s,;}]+',r'\1[REDACTED]',value)
        value=re.sub(r'https?://[^\s<>"\']+', '[URL]',value)
        return value[:3000]
    return value


def current_flags():
    names=('WI_AUTHORIZED_API_URL','WI_AUTHORIZED_API_TOKEN','WI_WERSS_FEED_URL','WI_WERSS_TOKEN')
    return {'provider_authorized':os.getenv('WI_PROVIDER_AUTHORIZED')=='1',
            **{name.lower()+'_configured':bool(os.getenv(name)) for name in names}}


def query_database():
    with db.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        now=conn.execute('SELECT now() AS cutoff').fetchone()['cutoff']
        def rows(sql,args=()):return conn.execute(sql,args).fetchall()
        report={'schema':db.SCHEMA,'cutoff_at':now,'read_only':True}
        report['job_states']=rows('''SELECT kind,status,business_state,count(*) AS n,
            sum(attempts) AS attempts,max(updated_at) AS latest_update FROM jobs
            GROUP BY kind,status,business_state ORDER BY kind,status''')
        report['article_states']=rows('''SELECT source_kind,integrity_status,analysis_allowed,count(*) AS n,
            count(*) FILTER(WHERE length(document->>'markdown')>0) AS with_text
            FROM articles WHERE duplicate_of IS NULL GROUP BY source_kind,integrity_status,analysis_allowed
            ORDER BY source_kind,integrity_status''')
        report['fact_states']=rows('''SELECT f.track,count(*) AS n,count(DISTINCT f.article_id) AS articles
            FROM facts f JOIN articles a ON a.id=f.article_id AND a.version=f.article_version
            WHERE f.active AND a.duplicate_of IS NULL GROUP BY f.track''')
        report['coverage_states']=rows('''SELECT scope_version,status,count(*) AS n,sum(discovered_count) AS observed_directory_entries,
            count(published_total) AS months_with_known_total,min(range_start) AS historical_start,max(range_end) AS historical_end
            FROM history_coverage GROUP BY scope_version,status ORDER BY status''')
        report['directory_states']=rows('''SELECT temporal_class,relevance,content_status,processing_status,count(*) AS n
            FROM directory_articles GROUP BY temporal_class,relevance,content_status,processing_status''')
        report['queue_checkpoints']=rows('''SELECT j.id,j.kind,j.status,j.business_state,j.attempts,j.max_attempts,
            j.available_at,j.lease_until,j.created_at,j.updated_at,m.subject,m.account_name,
            jsonb_strip_nulls(jsonb_build_object('account_id',j.payload->>'account_id','scope_version',j.payload->>'scope_version',
              'month',j.payload->>'month','cursor',j.payload->'cursor','offset',j.payload->'offset',
              'range_start',j.payload->>'range_start','range_end',j.payload->>'range_end',
              'shared_stream_job',j.payload->>'shared_stream_job','directory_id',j.payload->>'directory_id')) AS checkpoint,
            j.error FROM jobs j LEFT JOIN scope_members m ON m.id=j.payload->>'account_id'
            WHERE j.status IN ('queued','retry_wait','running','paused_budget','blocked','needs_login')
            ORDER BY CASE WHEN j.status='paused_budget' THEN 0 WHEN j.status='running' THEN 1 ELSE 2 END,j.created_at LIMIT 16''')
        budget_rows=rows("SELECT key,value,updated_at FROM runtime_state WHERE key LIKE %s OR key LIKE %s ORDER BY key",
                        ('public-request-budget:%','identity-host-budget:%'))
        report['budgets']=[{'key':r['key'],'counter':{k:v for k,v in r['value'].items() if k in ('used','limit','day','date','count')},
                            'updated_at':r['updated_at']} for r in budget_rows]
        report['quota_logs']=rows('''SELECT id,level,job_id,message,created_at FROM logs
            WHERE message ILIKE %s OR message ILIKE %s OR message ILIKE %s ORDER BY created_at DESC LIMIT 12''',
            ('%额度%','%预算%','%限频%'))
        report['oldest_unfinished']=rows('''SELECT kind,status,business_state,count(*) AS n,min(created_at) AS oldest,
            min(available_at) AS earliest_eligible FROM jobs WHERE status NOT IN ('completed','partial')
            GROUP BY kind,status,business_state''')
        report['worker_activity']=rows("SELECT max(created_at) AS latest_log,count(*) FILTER(WHERE created_at>now()-interval '10 minutes') AS logs_last_10_minutes FROM logs")
        report['running_leases']=rows("SELECT id,kind,attempts,max_attempts,lease_until,lease_until<now() AS lease_expired FROM jobs WHERE status='running'")
        tables=rows("SELECT tablename FROM pg_tables WHERE schemaname=%s",(db.SCHEMA,))
        report['channel_tables_present']=[r['tablename'] for r in tables if 'channel' in r['tablename']]
        return redact(report)


def local_health():
    try:
        response=httpx.get('http://127.0.0.1:18780/api/health',timeout=5,trust_env=False)
        return {'http_status':response.status_code,'body':response.json()}
    except Exception as exc:return {'error_type':type(exc).__name__}


def scheduled_task():
    if os.name!='nt':return {'available':False}
    script="""$t=Get-ScheduledTask -TaskName 'YanXu-WeChat-Intelligence' -ErrorAction Stop
$i=Get-ScheduledTaskInfo -TaskName 'YanXu-WeChat-Intelligence'
[pscustomobject]@{name=$t.TaskName;state=[string]$t.State;last_run=$i.LastRunTime.ToString('o');last_result=$i.LastTaskResult;next_run=$i.NextRunTime.ToString('o');action_count=$t.Actions.Count;trigger_count=$t.Triggers.Count} | ConvertTo-Json -Compress
"""
    try:
        result=subprocess.run(['powershell','-NoProfile','-Command',script],capture_output=True,text=True,
                              creationflags=subprocess.CREATE_NO_WINDOW,timeout=15)
        if result.returncode:return {'available':False,'exit_code':result.returncode}
        return json.loads(result.stdout)
    except Exception as exc:return {'available':False,'error_type':type(exc).__name__}


def response_evidence():
    outputs=[]
    for path in sorted((ROOT/'runtime/history').glob('*.json'))[-8:]:
        document=read_json(path)
        diagnostic=document.get('diagnostic') or {}
        outputs.append({'file':str(path.relative_to(ROOT)),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
            'observed_at':document.get('observed_at'),'provider':document.get('provider'),'endpoint':document.get('endpoint'),
            'request':{k:v for k,v in (document.get('request') or {}).items() if k in ('book_id','offset','count','latest')},
            'http_status':diagnostic.get('http_status'),'platform_code':diagnostic.get('platform_code'),
            'content_type':diagnostic.get('content_type'),'category':diagnostic.get('category'),
            'retry_after_seconds':diagnostic.get('retry_after_seconds'),'automatic_retry':diagnostic.get('automatic_retry')})
    return outputs


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',default=str(ROOT/'acceptance/channel-repair/baseline.json'))
    args=parser.parse_args()
    now=datetime.now(BJ)
    output={'observed_at':now.isoformat(),'no_wechat_requests_sent':True,
        'database':query_database(),'local_service':local_health(),'scheduled_task':scheduled_task(),
        'provider_configuration':current_flags(),'local_hold':redact(read_json(ROOT/'runtime/weread/request_pause.json')),
        'history_evidence':response_evidence(),
        'next_budget_reset_bj':(now+timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0).isoformat(),
        'source_code_findings':[
            {'function':'wi_runtime.consume_public_request','finding':'One daily public-request-budget key is shared by official identity discovery, official fulltext and WeRead; local600 cap is not evidence of upstream quota.'},
            {'function':'wi_runtime.schedule_scope','finding':'All PAUSED_BUDGET jobs are reset only on a new Beijing date; existing bucket remains exhausted throughout currentday regardless channel availability.'},
            {'function':'wi_worker.run_job','finding':'Current states collapse official verification into BLOCKED and local quota into PAUSED_BUDGET; no durable AUTH_REQUIRED/QUOTA_EXHAUSTED/RATE_LIMITED channel distinction yet.'},
            {'function':'wi_identity._reserve_host_budget','finding':'Identity host counter is charged before the shared budget debit; an exhausted global bucket can still consume a host-reservation without a pagefetch.'},
            {'function':'wi_worker.weread_read','finding':'Cached verified text is reusable without WeRead network calls; local extraction is not contingent on network quota.'}],
        'safety':{'read_only_database_transaction':True,'credentials_logged':False,'holds_reset':False,'budgets_reset':False}}
    path=Path(args.output);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(output,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    print(json.dumps({'report':str(path),'database_cutoff':output['database']['cutoff_at'],
        'local_health':output['local_service'],'task':output['scheduled_task'],
        'budget_counters':len(output['database']['budgets']),'history_evidence':output['history_evidence']},
        ensure_ascii=False,default=str))


if __name__=='__main__':main()
