"""Read-only collection receipts and resumable checkpoints; never a collector."""
import sys,json,hashlib
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
from wi_channels import sanitize
from ensure_running import health

def main():
    folder=Path(sys.argv[1]).resolve()
    if not folder.is_relative_to(ROOT):raise ValueError('Project evidence path required')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    baseline=json.loads((folder/'before.json').read_text('utf-8'));start=baseline['observed_at']
    with db.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        rows=lambda sql,args=():conn.execute(sql,args).fetchall()
        channels=rows('SELECT c.*,b.day_bj,b.used FROM collection_channels c LEFT JOIN channel_budget_counters b ON c.channel_id=b.channel_id AND b.day_bj=(now() AT TIME ZONE \'Asia/Shanghai\')::date ORDER BY c.channel_id')
        holds=rows("SELECT * FROM channel_host_holds WHERE state NOT IN ('READY','UNKNOWN') ORDER BY channel_id,host")
        queue=rows('SELECT kind,status,paused,count(*) n FROM jobs GROUP BY kind,status,paused ORDER BY kind,status,paused')
        checks=rows("SELECT id,kind,source_id,status,paused,channel_id,channel_scope,blocked_state,blocked_condition,resume_after,attempts,network_attempts,max_attempts,available_at,lease_until,payload,error,updated_at FROM jobs WHERE status NOT IN ('completed','partial') ORDER BY created_at,id")
        for j in checks:j['payload_sha256']=hashlib.sha256(json.dumps(j['payload'],sort_keys=True,default=str).encode()).hexdigest()
        shards=rows('SELECT * FROM article_search_shards ORDER BY campaign_id,created_at,id')
        searches=rows("SELECT s.path,s.provider,count(*) shards,sum(s.actual_search_count) executions,count(DISTINCT s.account_id) source_members,count(*) FILTER(WHERE s.status='NEEDS_OPERATOR_SEARCH') needs_operator FROM article_search_shards s GROUP BY s.path,s.provider ORDER BY s.path,s.provider")
        observed=rows('SELECT provider,status,http_status,response_type,count(*) n FROM article_search_observations GROUP BY provider,status,http_status,response_type ORDER BY provider,status')
        failures=rows('SELECT failure_kind,http_status,response_type,actual_request_sent,count(*) n FROM article_acquisition_observations WHERE observed_at>=%s GROUP BY failure_kind,http_status,response_type,actual_request_sent ORDER BY n DESC',(start,))
        failed_logs=rows("SELECT id,job_id,level,message,details,created_at FROM logs WHERE created_at>=%s AND level IN ('error','warning') ORDER BY created_at DESC LIMIT 100",(start,))
        jobs_actual=rows("SELECT kind,status,channel_id,count(*) n,sum(network_attempts) network_attempts FROM jobs WHERE created_at>=%s OR updated_at>=%s GROUP BY kind,status,channel_id ORDER BY kind,status,channel_id",(start,start))
        references=rows("SELECT id,title,url,source_kind,published_at,version,integrity_status,content_hash FROM articles WHERE duplicate_of IS NULL AND analysis_allowed AND collected_at>=%s ORDER BY collected_at DESC LIMIT 40",(start,))
        preservation={}
        for name in ('article_versions','companies','funding_events','facts','scope_members','scope_versions'):
            values=rows('SELECT * FROM '+name)
            current={str(r.get('id') or str(r.get('article_id'))+':'+str(r.get('version'))):hashlib.sha256(json.dumps(r,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest() for r in values}
            prior=baseline['preservation'][name]['hashes']
            preservation[name]={'baseline_rows':baseline['preservation'][name]['count'],'baseline_hash_keys':len(prior),'current_rows':len(values),
                'hash_key_collision_limits_full_comparison':len(prior)!=baseline['preservation'][name]['count'] or len(current)!=len(values),
                'missing_baseline_ids':[k for k in prior if k not in current],
                'changed_baseline_ids':[k for k,h in prior.items() if k in current and current[k]!=h]}
    checkpoint=folder/('task-checkpoints-'+stamp+'.json')
    checkpoint.write_text(json.dumps(sanitize({'observed_at':datetime.now(timezone.utc).isoformat(),'jobs':checks,'article_search_shards':shards,'payloads_not_modified_by_export':True}),ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    status={'observed_at':datetime.now(timezone.utc).isoformat(),'collection_started_at':start,'health':health(18780,'/api/health'),
            'channels':channels,'host_holds':holds,'queue':queue,'search_execution_groups':searches,'search_response_groups':observed,
            'acquisition_observation_groups':failures,'actual_job_execution_groups':jobs_actual,'recent_failure_logs':failed_logs,
            'recent_complete_body_samples':references,'checkpoint_path':str(checkpoint),
            'baseline_preservation':preservation,
            'checkpoint_sha256':hashlib.sha256(checkpoint.read_bytes()).hexdigest(),
            'history_window_complete':False,'operator_search_bridge_is_autonomous':False}
    path=folder/('operational-status-'+stamp+'.json')
    path.write_text(json.dumps(sanitize(status),ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    print(json.dumps({'path':str(path),'checkpoint':str(checkpoint),'health':status['health'],
        'search_execution_groups':searches,'channels':[{'id':x['channel_id'],'state':x['state'],'used':x['used'],'limit':x['daily_limit']} for x in channels]},ensure_ascii=False,default=str))

if __name__=='__main__':main()
