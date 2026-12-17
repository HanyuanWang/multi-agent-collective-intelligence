"""Frozen-window history streams, month shards and honest coverage accounting.

One provider page stream is shared by all months for an account. No title-only
negative filtering is performed. A provider EOF proves only that provider's
stream ended, never independently proves two years of publication coverage.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import wi_db as db
import wi_scope as scope
import wi_weread as weread

BJ = timezone(timedelta(hours=8))
CRITICAL = weread.GLOBAL_HOLDS


def _member(account_id):
    member = db.one('SELECT * FROM scope_members WHERE id=%s', (account_id,))
    if not member: raise ValueError('历史任务账号不属于已冻结范围')
    return member


def _version(version_id):
    result = db.one('SELECT * FROM scope_versions WHERE version_id=%s', (version_id,))
    if not result: raise ValueError('历史任务的范围版本不存在')
    return result


def _coverage_update(member, status, reason='', proof=None):
    proof = proof or {}
    return db.one('''UPDATE history_coverage SET status=%s,blocking_reason=%s,proof=proof || %s,
        checked_at=now(),updated_at=now() WHERE account_id=%s AND status<>'VERIFIABLE_COMPLETE' RETURNING id''',
        (status, reason, db.Jsonb(proof), member['id']))


def _set_capability(member, state, reason=''):
    db.one('UPDATE scope_members SET history_capability=%s,blocking_reason=%s WHERE id=%s RETURNING id',
           (state, reason, member['id']))


def _block(member, reason, category='not_configured', cursor=0, run_kind='historical', evidence=None):
    evidence = evidence or {}
    coverage = 'RESTRICTED' if category in CRITICAL else 'TOTAL_UNKNOWN'
    proof = {'provider':'weread_authenticated','restriction_category':category,
             'inherited_channel_block':not bool(evidence),'directory_complete':False,
             'response_evidence':{k:evidence[k] for k in ('path','sha256') if k in evidence}}
    _coverage_update(member, coverage, reason, proof)
    _set_capability(member, coverage, reason)
    response = {'articles':[], 'request_sent':bool(evidence), 'blocked_reason':reason,
                'category':category, 'response_evidence':evidence.get('document',{})}
    batch = scope.record_batch(member['id'],'weread_authenticated',
        {'book_id':member.get('stable_id'),'offset':cursor,'run_kind':run_kind},response,
        cursor_in={'offset':cursor},cursor_out={'offset':cursor},status='BLOCKED',
        raw_response_path=evidence.get('path',''),details=proof)
    return {'delivery_status':'BLOCKED','business_state':'BLOCKED','account_id':member['id'],
            'scope_version':member['scope_version'],'batch_id':batch['id'],'reason':reason,
            'restriction_category':category,'checkpoint':{'offset':cursor},
            'directory_complete':False,'coverage_guarantee':'unknown'}


def start_scope_backfill(scope_version=None):
    """Persist every account and account-month shard, including unresolved sources."""
    version = scope_version or scope.current_scope()['version_id']
    accounts = scope.scope_rows(version)
    account_specs=[]; month_specs=[]
    for member in accounts:
        run_id='history:'+version+':'+member['id']
        payload={'account_id':member['id'],'scope_version':version,'offset':0,
                 'run_id':run_id,'run_kind':'historical','manual_probe':False}
        account_specs.append(('history_backfill',payload,run_id+':page:0',member.get('source_id')))
    account_jobs=_enqueue_many(account_specs)
    by_account={job['payload']['account_id']:job['id'] for job in account_jobs}
    all_months=db.rows('SELECT account_id,month,range_start,range_end FROM history_coverage WHERE scope_version=%s ORDER BY account_id,month',(version,))
    members_by_id={member['id']:member for member in accounts}
    for month in all_months:
        member=members_by_id.get(month['account_id'])
        if member:
            run_id='history:'+version+':'+member['id']
            payload={'account_id':member['id'],'scope_version':version,'offset':0,
                     'run_id':run_id,'run_kind':'historical','manual_probe':False}
            shard={**payload,'month':month['month'],'range_start':month['range_start'].isoformat(),
                   'range_end':month['range_end'].isoformat(),'shared_stream_job':by_account[member['id']]}
            month_specs.append(('history_month',shard,run_id+':month:'+month['month'],member.get('source_id')))
    month_jobs=_enqueue_many(month_specs)
    return {'scope_version':version,'account_jobs':[job['id'] for job in account_jobs],'month_jobs':[job['id'] for job in month_jobs],
            'accounts':len(accounts),'months':len(month_jobs),'directory_complete':False}


def _enqueue_many(specs):
    if not specs:return []
    with db.connection() as conn:
        with conn.cursor() as cursor:
            cursor.executemany('''INSERT INTO jobs(id,kind,payload,dedupe_key,source_id)
                VALUES(%s,%s,%s,%s,%s) ON CONFLICT(dedupe_key) DO NOTHING''',
                [(hashlib.sha256(key.encode()).hexdigest()[:32],kind,db.Jsonb(payload),key,source)
                 for kind,payload,key,source in specs])
        # Return original identifiers/statuses on repeated bootstrap. Do not
        # reset an existing blocked, paused, running or completed checkpoint.
        rows=conn.execute('SELECT id,kind,payload,dedupe_key FROM jobs WHERE dedupe_key=ANY(%s)',
                          ([spec[2] for spec in specs],)).fetchall()
    by_key={row['dedupe_key']:row for row in rows}
    return [by_key[spec[2]] for spec in specs]


def _check_budget(limit=None):
    """Resource ceiling for free calls; no payment or automatic budget increase."""
    from wi_channels import ensure_channels,bootstrap_legacy_budget
    ensure_channels();bootstrap_legacy_budget()
    policy=db.one('SELECT daily_limit FROM collection_channels WHERE channel_id=%s',('weread',))
    ceiling=int(limit if limit is not None else policy['daily_limit'])
    if ceiling<1: return False,0,ceiling
    counter=db.one('SELECT used FROM channel_budget_counters WHERE channel_id=%s AND day_bj=%s',
                   ('weread',datetime.now(BJ).date()))
    used=(counter or {}).get('used',0)
    return used<ceiling,used,ceiling


def _body_job(member,entry,directory,run_id):
    if directory['temporal_class']=='OUTSIDE': return None
    # No negative classification is made from a title or missing body. Unknown
    # publication timestamps remain work to resolve, never excluded by date.
    if entry.get('review_id'):
        payload={**entry,'book_id':member['stable_id'],'account_id':member['id'],
                 'scope_version':member['scope_version'],'directory_id':directory['id'],
                 'manual_probe':False,'run_id':run_id}
        key='scope-body:'+directory['id']
        if directory.get('article_id'):
            from wi_runtime import config
            interval=int(config()['historical_recheck_days'])*86400
            previous=db.one('SELECT last_checked_at FROM articles WHERE id=%s',(directory['article_id'],))
            if previous and (datetime.now(timezone.utc)-previous['last_checked_at']).total_seconds()>=interval:
                payload['refresh']=True
                key+=':revision:'+str(int(datetime.now(timezone.utc).timestamp())//interval)
        return db.enqueue('weread_read',payload,key,member.get('source_id'))
    if entry.get('url'):
        return db.enqueue('acquire',{'url':entry['url'],'source_kind':'wechat','store_content':True,
            'account_id':member['id'],'scope_version':member['scope_version'],'directory_id':directory['id']},
            'scope-url:'+directory['id'],member.get('source_id'))
    db.one("UPDATE directory_articles SET processing_status='BLOCKED',relevance_reason=%s WHERE id=%s RETURNING id",
           ('目录缺少可读取的文章标识或原文链接，仍待判定',directory['id']))
    return None


def process_history_page(account_id, cursor=0, run_id='', run_kind='historical', manual_probe=False,
                         latest=False, request_budget=None, overlap_hours=None):
    member=_member(account_id)
    version=_version(member['scope_version'])
    cursor=max(0,int(cursor))
    run_id=run_id or ('history:'+member['scope_version']+':'+account_id)
    if not member.get('stable_id'):
        return _block(member,member.get('blocking_reason') or '公众号稳定标识及官方身份尚待确认，不能按机构名称猜测绑定',
                      cursor=cursor,run_kind=run_kind)
    current_status=weread.status()
    if current_status.get('login_required'):
        return _block(member,'微信读书需要本人完成登录授权','auth_expired',cursor,run_kind)
    rate_due=(current_status.get('local_pause_category')=='rate_limited' and
              weread._rate_elapsed(weread._read(weread.STATE/'request_pause.json')))
    if current_status.get('local_pause_active') and current_status.get('local_pause_category') in CRITICAL and not rate_due:
        category=current_status['local_pause_category']
        return _block(member,weread.CATEGORIES.get(category,'微信读书通道受限'),category,cursor,run_kind)
    allowed,used,ceiling=_check_budget(request_budget)
    if not allowed:
        return {'delivery_status':'PAUSED_BUDGET','business_state':'PAUSED_BUDGET','account_id':account_id,
                'checkpoint':{'offset':cursor},'daily_used':used,'daily_ceiling':ceiling,
                'reason':'达到已配置请求预算，保留检查点与剩余页，不扩大预算','directory_complete':False}
    try:
        result=weread.list_articles(member['stable_id'],offset=cursor,count=20,
                                   latest=latest,manual_probe=manual_probe)
    except weread.WeReadUnavailable as blocked:
        return _block(member,str(blocked),blocked.category,cursor,run_kind,
                      getattr(blocked,'response_evidence',None))
    overlap=int(overlap_hours if overlap_hours is not None else version['rules'].get('incremental_overlap_hours',72))
    now=datetime.now(timezone.utc)
    # Query conditions include frozen requested bounds; the upstream protocol
    # accepts only offset/count and does not assert server-side date filtering.
    query={'book_id':member['stable_id'],'offset':cursor,'count':20,'run_kind':run_kind,
           'requested_historical_start':version['historical_start'].isoformat(),
           'requested_historical_end':version['historical_end'].isoformat(),
           'incremental_start':version['incremental_start'].isoformat(),'overlap_hours':overlap,
           'requested_overlap_start':max(version['incremental_start'],now-timedelta(hours=overlap)).isoformat(),
           'upstream_date_filter_supported':False,'latest_only':latest}
    evidence=result.get('response_evidence',{})
    response={'articles':result.get('articles',[]),'raw_response':result.get('raw_response'),
              'request_sent':True,'directory_end_observed':result.get('directory_end_observed',False)}
    page_fingerprint=hashlib.sha256(json.dumps([
        {k:entry.get(k) for k in ('review_id','url','published_at')} for entry in result.get('articles',[])],
        ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    repeated=None
    if result.get('articles') and cursor and not latest:
        repeated=db.one('''SELECT id,cursor FROM directory_batches WHERE account_id=%s
            AND details->>'page_fingerprint'=%s AND (cursor->>'offset')::integer<>%s
            ORDER BY observed_at DESC LIMIT 1''',(account_id,page_fingerprint,cursor))
    batch=scope.record_batch(account_id,'weread_authenticated',query,response,
        cursor_in={'offset':cursor},cursor_out={'offset':result['next_offset']},
        end_basis=result.get('end_basis',''),coverage_guarantee='unknown',raw_response_path=evidence.get('path',''),
        details={'source_response_sha256':evidence.get('sha256'),'page_fingerprint':page_fingerprint,
                 'upstream_history_completeness_guaranteed':False,'history_complete':False})
    if repeated:
        return _block(member,'历史接口在不同游标返回相同文章批次，停止继续翻页并保留响应证据',
                      'parse_error',cursor,run_kind)
    body_jobs=[]
    for entry in result.get('articles',[]):
        directory=scope.record_directory_entry(account_id,{**entry,'storage_authorized':member.get('permissions',{}).get('store_content'),
            'permission_reason':'本人授权会话可读；逐篇正文存储授权另行保留核实状态',
            'acquisition_channel':'weread_authenticated','relevance':'PENDING',
            'relevance_reason':'目录文章须完成正文或人工判定；标题不作为排除依据'},batch['id'],member['scope_version'])
        queued=_body_job(member,{**entry,'run_kind':run_kind},directory,run_id)
        if queued: body_jobs.append(queued['id'])
    _set_capability(member,'PARTIAL' if result.get('articles') else 'TOTAL_UNKNOWN',
                    '微信读书目录总量及历史深度尚无独立完整性证明')
    # Months with observed entries are partial, all other months remain unknown.
    # EOF, latest-only or crossing the start boundary never upgrades to complete.
    proof={'provider':'weread_authenticated','batch_id':batch['id'],'run_id':run_id,
           'provider_end_observed':bool(result.get('directory_end_observed')),
           'end_basis':result.get('end_basis',''),'independent_directory_evidence':None,
           'crosscheck_evidence':None,'upstream_history_completeness_guaranteed':False,
           'latest_only':latest,'overlap_hours':overlap}
    db.one('''UPDATE history_coverage c SET status=CASE WHEN
        EXISTS(SELECT 1 FROM directory_articles d WHERE d.account_id=c.account_id
            AND d.published_at>=c.range_start AND d.published_at<c.range_end)
        THEN 'PARTIAL' ELSE 'TOTAL_UNKNOWN' END,proof=c.proof || %s,
        discovered_count=(SELECT count(*) FROM directory_articles d WHERE d.account_id=c.account_id
            AND d.published_at>=c.range_start AND d.published_at<c.range_end),
        checked_at=now(),updated_at=now(),blocking_reason=%s
        WHERE account_id=%s AND status<>'VERIFIABLE_COMPLETE' RETURNING id''',
        (db.Jsonb(proof),'上游目录不保证完整，总量未知',account_id))
    continuation=None
    if result.get('has_more') and not latest:
        next_cursor=int(result['next_offset'])
        if next_cursor<=cursor:
            return _block(member,'历史目录游标未前进，保留检查点避免死循环','parse_error',cursor,run_kind)
        payload={'account_id':account_id,'scope_version':member['scope_version'],'offset':next_cursor,
                 'run_id':run_id,'run_kind':run_kind,'manual_probe':False,'latest':False}
        if request_budget is not None: payload['request_budget']=request_budget
        continuation=db.enqueue('history_backfill',payload,run_id+':page:'+str(next_cursor),member.get('source_id'))
    return {'delivery_status':'PARTIAL','business_state':'PARTIAL','account_id':account_id,
            'scope_version':member['scope_version'],'batch_id':batch['id'],'discovered':len(result.get('articles',[])),
            'body_job_ids':body_jobs,'continuation_job_id':continuation['id'] if continuation else None,
            'checkpoint':{'offset':result['next_offset']},'provider_stream_end_observed':bool(result.get('directory_end_observed')),
            'coverage':result.get('coverage'),'history_complete':False,'directory_complete':False,
            'reason':'已有目录或正文处理工作；缺少独立完整目录基准，不能宣布历史全量完成'}


def run_history_job(job):
    p=job.get('payload') or {}
    account_id=p.get('account_id') or p.get('member_id') or p.get('scope_member_id')
    if not account_id: raise ValueError('历史任务缺少冻结范围账号 ID')
    return process_history_page(account_id,cursor=p.get('offset',p.get('cursor',0)),run_id=p.get('run_id',p.get('cycle_key',job['id'])),
        run_kind=p.get('run_kind','historical'),manual_probe=p.get('manual_probe',False),
        latest=p.get('latest',False),request_budget=p.get('request_budget'),overlap_hours=p.get('overlap_hours'))


def run_month_job(job):
    p=job.get('payload') or {}
    account_id=p.get('account_id') or p.get('member_id') or p.get('scope_member_id')
    row=db.one('SELECT * FROM history_coverage WHERE account_id=%s AND month=%s',(account_id,p.get('month')))
    if not row: raise ValueError('月度分片不属于冻结范围')
    status=row['status']
    state='COMPLETED' if status=='VERIFIABLE_COMPLETE' else 'BLOCKED' if status in ('RESTRICTED','UNPROCESSED') else 'PARTIAL'
    return {'delivery_status':state,'business_state':state,'account_id':account_id,'month':row['month'],
            'range_start':row['range_start'].isoformat(),'range_end':row['range_end'].isoformat(),
            'coverage_status':status,'reason':row['blocking_reason'] or '上游目录总量未知，仍待独立证据',
            'discovered':row['discovered_count'],'published_total':row['published_total'],
            'checkpoint':{'shared_account_stream':p.get('shared_stream_job'),'proof':row['proof']},
            'directory_complete':status=='VERIFIABLE_COMPLETE'}


def run_incremental_job(job):
    """Use overlap-aware history where reachable, otherwise truthful latest-only."""
    p=dict(job.get('payload') or {})
    p['run_kind']='incremental'
    if 'overlap_hours' not in p and 'overlap_days' in p: p['overlap_hours']=int(p['overlap_days'])*24
    p['latest']=not weread.status().get('history_route_reachable',False)
    return run_history_job({**job,'payload':p})
