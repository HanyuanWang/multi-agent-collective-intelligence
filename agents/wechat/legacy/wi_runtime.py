"""Persistent dispatch, resource pauses and real per-target runtime observations."""
import json
from datetime import datetime,timezone,timedelta
from psycopg.types.json import Jsonb
import wi_db as db

BJ=timezone(timedelta(hours=8))


class BudgetPaused(RuntimeError):
    business_state='PAUSED_BUDGET'
    channel_state='QUOTA_EXHAUSTED'
    stop_requests=True


def config(): return json.loads((db.ROOT/'delivery_config.json').read_text('utf-8'))


def consume_public_request(channel='official_articles',host=None):
    # Retain the historical shared counter as evidence; all new debits are
    # independent per channel. No external quota or paid authorization is reset.
    from wi_channels import consume_request
    return consume_request(channel,host=host)


def mark_monitor(job,state,result=None):
    payload=job.get('payload',{})
    rid=payload.get('monitor_run_id')
    if rid:
        db.one('''UPDATE monitor_runs SET business_state=%s,ended_at=now(),discovered_count=%s,
            details=details || %s WHERE id=%s RETURNING id''',
            (state,(result or {}).get('discovered',0),Jsonb(result or {}),rid))


def schedule_scope():
    import wi_scope
    scope=wi_scope.current_scope()
    if not scope:return
    now=datetime.now(BJ)
    hours=max(1,int(config()['incremental_interval_hours']))
    period=now.replace(hour=(now.hour//hours)*hours,minute=0,second=0,microsecond=0)
    key=period.isoformat()
    version=scope['version_id']
    # Persist a request for EVERY frozen member, including unknown identities.
    with db.connection() as conn:
        for member in conn.execute('SELECT * FROM scope_members WHERE scope_version=%s',(version,)).fetchall():
            run=conn.execute('''INSERT INTO monitor_runs(id,scope_version,scope_member_id,run_kind,period_key,day_bj)
                VALUES(%s,%s,%s,'incremental',%s,%s)
                ON CONFLICT(scope_member_id,run_kind,period_key) DO NOTHING RETURNING id''',
                (db.uid(),version,member['id'],key,now.date())).fetchone()
            if not run:continue
            payload={'account_id':member['id'],'scope_version':version,'mode':'incremental',
                     'overlap_days':config()['incremental_overlap_days'],'monitor_run_id':run['id'],
                     'cycle_key':key,'cursor':0,'manual_probe':False}
            conn.execute('''INSERT INTO jobs(id,kind,payload,dedupe_key,source_id) VALUES(%s,'scope_incremental',%s,%s,%s)
                ON CONFLICT(dedupe_key) DO NOTHING''',
                (db.uid(),Jsonb(payload),'scope-increment:'+member['id']+':'+key,member.get('source_id')))
    # Only channel-specific eligible jobs resume. AUTH_REQUIRED is never reset
    # just because the date changed or a credentials file happens to exist.
    from wi_channels import resume_eligible_jobs
    resume_eligible_jobs()


def settle_nonfetch_shards():
    """Batch checkpoint local month checks only after the shared stream is blocked.

    This records no HTTP requests, no discovered contents, and no completeness.
    Month tasks remain BLOCKED/PARTIAL rather than calling this data delivered.
    """
    with db.connection() as conn:
        result=conn.execute('''UPDATE jobs j SET
            status=CASE WHEN c.status='RESTRICTED' THEN 'blocked' ELSE 'partial' END,
            business_state=CASE WHEN c.status='RESTRICTED' THEN 'BLOCKED' ELSE 'PARTIAL' END,
            error=c.blocking_reason,updated_at=now(),
            result=jsonb_build_object('delivery_status',CASE WHEN c.status='RESTRICTED' THEN 'BLOCKED' ELSE 'PARTIAL' END,
              'account_id',c.account_id,'month',c.month,'scope_version',c.scope_version,
              'coverage_status',c.status,'reason',c.blocking_reason,'directory_complete',false,
              'checkpoint',jsonb_build_object('range_start',c.range_start,'range_end',c.range_end),
              'no_network_request',true,'batch_local_checkpoint',true)
            FROM history_coverage c WHERE j.kind='history_month' AND j.status='queued'
              AND j.payload->>'account_id'=c.account_id AND j.payload->>'month'=c.month
              AND c.status IN ('TOTAL_UNKNOWN','RESTRICTED') AND EXISTS
               (SELECT 1 FROM jobs parent WHERE parent.id=j.payload->>'shared_stream_job' AND parent.business_state='BLOCKED')''')
        count=result.rowcount
    if count:db.log('批量保存受阻月份检查点；未发起网络请求，目录仍未知或受限',details={'months':count,'directory_complete':False})
    return count


def initialize_scope():
    import wi_scope,wi_history
    scope=wi_scope.freeze_scope()
    version=scope['version_id']
    key='backfill-initialized:'+version
    if not db.one('SELECT key FROM runtime_state WHERE key=%s',(key,)):
        outcome=wi_history.start_scope_backfill(version)
        db.one('INSERT INTO runtime_state(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING RETURNING key',
               (key,Jsonb({'initialized':True,'result':outcome})))
    from wi_identity import seed_identity_jobs
    seed_identity_jobs(version)
    schedule_scope()
    return scope
