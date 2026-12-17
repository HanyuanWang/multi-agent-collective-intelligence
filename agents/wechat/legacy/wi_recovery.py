"""Repair channel dependencies without deleting payloads, cursors or evidence."""
from datetime import datetime,timezone,timedelta
from urllib.parse import urlsplit
from psycopg.types.json import Jsonb
import wi_db as db
import wi_channels as channels


def job_route(job):
    channel=channels.channel_for_job(job)
    host=channels.scope_for_job({**job,'channel_id':channel})
    p=job.get('payload',{})
    if (job.get('kind')=='acquire' and job.get('status') not in ('completed','partial')
        and p.get('snapshot_provenance') and p.get('source_kind')=='official'
        and not p.get('refresh') and p.get('store_content',True)):
        from wi_acquisition import canonical_url
        cached=db.one('''SELECT analysis_allowed,document FROM articles WHERE url=%s
            AND source_kind='official' AND analysis_allowed AND duplicate_of IS NULL
            AND document->'metadata'->'content_storage_allowed'='true'::jsonb
            AND document->'metadata'->'offline_snapshot_reparse'='true'::jsonb LIMIT 1''',
            (canonical_url(p['url']),))
        metadata=(cached or {}).get('document',{}).get('metadata',{})
        if (cached and cached['analysis_allowed'] and metadata.get('content_storage_allowed') is True
            and metadata.get('offline_snapshot_reparse') is True):return 'local_processing',''
    if job.get('kind') in ('history_backfill','scope_incremental') and p.get('account_id'):
        member=db.one('SELECT stable_id FROM scope_members WHERE id=%s',(p['account_id'],))
        if member and not member['stable_id']:return 'local_processing',''
    if job.get('kind')=='source_identity' and not host:
        member=db.one('SELECT official_url FROM scope_members WHERE id=%s',(p.get('account_id'),))
        host=urlsplit((member or {}).get('official_url','')).hostname or ''
    if job.get('kind')=='weread_read' and job.get('status') not in ('completed','partial') and not p.get('refresh'):
        from wi_runtime import config
        cached=db.one('''SELECT last_checked_at FROM articles WHERE analysis_allowed AND duplicate_of IS NULL
            AND document->'metadata'->>'weread_review_id'=%s LIMIT 1''',(p.get('review_id',''),))
        if cached and (datetime.now(timezone.utc)-cached['last_checked_at']).total_seconds()<int(config()['historical_recheck_days'])*86400:
            return 'local_processing',''
    return channel,host


def normalize_existing_jobs():
    rows=db.rows("SELECT * FROM jobs WHERE channel_id='' OR status IN ('paused_budget','needs_login')")
    changed=0
    with db.connection() as conn:
        for job in rows:
            channel,host=job_route(job)
            conn.execute('UPDATE jobs SET channel_id=%s,channel_scope=%s WHERE id=%s',(channel,host,job['id']))
            if job['status']=='paused_budget':
                conn.execute('''UPDATE jobs SET status='quota_exhausted',blocked_state='QUOTA_EXHAUSTED',
                    blocked_condition=%s,resume_after=%s WHERE id=%s''',
                    ('旧共享本地预算暂停；按独立通道剩余额度恢复，不重置原计数',channels.reset_at(),job['id']))
            elif job['status']=='needs_login':
                conn.execute("UPDATE jobs SET status='auth_required',blocked_state='AUTH_REQUIRED',blocked_condition=%s WHERE id=%s",
                             ('此通道本人有效授权及真实复验成功后恢复',job['id']))
            changed+=1
    # A known actual official verification holds only the WeRead dependency.
    policy=db.one('SELECT * FROM collection_channels WHERE channel_id=%s',('weread',))
    if policy and policy['state']=='AUTH_REQUIRED':
        with db.connection() as conn:
            count=conn.execute('''UPDATE jobs SET status='auth_required',blocked_state='AUTH_REQUIRED',
                business_state='BLOCKED',blocked_condition=%s,resume_after=NULL
                WHERE channel_id='weread' AND status IN ('blocked','queued','retry_wait','needs_login')''',
                (policy['next_allowed_condition'],)).rowcount
        changed+=count
    if changed:db.log('已按真实通道重建暂停依赖；保留所有账号、月份、游标及任务ID',details={'jobs_updated':changed,'payloads_changed':False})
    return {'jobs_updated':changed,'payloads_changed':False}


def channel_guard(job):
    """Admission check only; actual adapters meter immediately before a request."""
    channel,host=job_route(job)
    db.one('UPDATE jobs SET channel_id=%s,channel_scope=%s WHERE id=%s RETURNING id',(channel,host,job['id']))
    if channel in ('local_processing','manual_archive'):return channel,host
    channels.inherit_public_hold(channel,host)
    policy=db.one('SELECT * FROM collection_channels WHERE channel_id=%s',(channel,))
    scoped=db.one('SELECT * FROM channel_host_holds WHERE channel_id=%s AND host=%s',(channel,host)) if host else None
    blocked=channels._blocked(policy,channel) or channels._blocked(scoped,channel,host)
    if blocked and blocked.channel_state=='AUTH_REQUIRED' and channel in ('authorized_api','authorized_rss'):
        import os
        endpoint='WI_AUTHORIZED_API_URL' if channel=='authorized_api' else 'WI_WERSS_FEED_URL'
        flag='WI_AUTHORIZED_API_AUTHORIZED' if channel=='authorized_api' else 'WI_WERSS_AUTHORIZED'
        if os.getenv(flag,os.getenv('WI_PROVIDER_AUTHORIZED',''))=='1' and os.getenv(endpoint):
            return channel,host  # Real provider admission remains revision-bound.
    if blocked:raise blocked
    return channel,host


def capture_result(job,result,channel,host):
    state=result.get('channel_state')
    if state in ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED'):
        policy=db.one('SELECT * FROM collection_channels WHERE channel_id=%s',(result.get('channel_id') or channel,)) or {}
        raise channels.ChannelBlocked(result.get('channel_id') or channel,state,result.get('reason',''),
            retry_at=result.get('retry_at') or policy.get('retry_at'),
            next_allowed_condition=result.get('next_allowed_condition') or policy.get('next_allowed_condition',''),
            host=result.get('channel_scope') or host)
    category=result.get('restriction_category')
    if category in ('verification_required','auth_expired','access_denied','access_restricted','rate_limited') and channel=='weread':
        policy=db.one('SELECT * FROM collection_channels WHERE channel_id=%s',('weread',)) or {}
        state='RATE_LIMITED' if category=='rate_limited' else 'AUTH_REQUIRED'
        raise channels.ChannelBlocked('weread',state,result.get('reason',''),retry_at=policy.get('retry_at'),
             next_allowed_condition=policy.get('next_allowed_condition','本人完成验证后进行一次实际复验'))
    if result.get('delivery_status')=='PAUSED_BUDGET':
        raise channels.ChannelBlocked(channel,'QUOTA_EXHAUSTED',result.get('reason',''),
             retry_at=channels.reset_at(),next_allowed_condition='此通道北京时间次日额度重置后恢复',host=host)
    return result


def seed_fallback_jobs():
    """Configured legitimate providers are optional; absent credentials are not success."""
    import os
    import wi_scope
    scope=wi_scope.current_scope()
    if not scope:return {'queued':0}
    jobs=[]
    for channel,key in (('authorized_api','WI_AUTHORIZED_API_URL'),('authorized_rss','WI_WERSS_FEED_URL')):
        flag='WI_AUTHORIZED_API_AUTHORIZED' if channel=='authorized_api' else 'WI_WERSS_AUTHORIZED'
        if os.getenv(flag,os.getenv('WI_PROVIDER_AUTHORIZED',''))!='1' or not os.getenv(key):continue
        import hashlib,json
        token_key='WI_AUTHORIZED_API_TOKEN' if channel=='authorized_api' else 'WI_WERSS_TOKEN'
        revision=hashlib.sha256(json.dumps([os.getenv(key,''),os.getenv(token_key,''),
            os.getenv(flag,os.getenv('WI_PROVIDER_AUTHORIZED','')),os.getenv('WI_AUTHORIZED_API_DAILY_LIMIT','')]).encode()).hexdigest()
        for member in wi_scope.scope_rows():
            if not member['stable_id']:continue
            payload={'account_id':member['id'],'scope_version':scope['version_id'],'channel_id':channel,
                     'storage_authorized':bool(member.get('permissions',{}).get('store_content')),
                     'permission_reason':'按原有通道授权范围；未确认保存权限时仅保留目录',
                     'cursor':None,'provider_config_revision':revision}
            item=db.enqueue('fallback_discover',payload,'configured-fallback:'+scope['version_id']+':'+member['id']+':'+channel+':'+revision,member.get('source_id'))
            jobs.append(item['id'])
    return {'queued':len(jobs),'job_ids':jobs}


def initialize_channels():
    channels.ensure_channels()
    imported=channels.bootstrap_legacy_budget()
    channels.sync_status()
    routes=normalize_existing_jobs()
    fallback=seed_fallback_jobs()
    resumed=channels.resume_eligible_jobs(1000)
    return {'legacy_budget_import':imported,'routes':routes,'fallback':fallback,'resume':resumed}


def revalidate_stored_indexes():
    """Correct known collection-page false positives with immutable old versions."""
    import re
    from wi_acquisition import parse_document,is_directory_url
    from wi_processing import record_processing
    corrected=[]
    rows=db.rows("SELECT * FROM articles WHERE source_kind='official' AND analysis_allowed AND duplicate_of IS NULL")
    for old in rows:
        parsed=urlsplit(old['url'])
        newsletter=bool(re.search(r'/newsletter(?:/|$)',parsed.path,re.I))
        publisher_intro=(parsed.hostname or '').lower().removeprefix('www.')=='jpmorgan.com'
        document=old.get('document') or {}
        saved_html=document.get('html') or ''
        document_viewer=bool(('data-pdf-url' in saved_html or 'pdf-viewer' in saved_html) and '<canvas' in saved_html)
        if not (is_directory_url(old['url']) or newsletter or publisher_intro or document_viewer):
            continue
        if not document.get('html'):continue
        revised=parse_document(document['html'],old['url'],source_kind='official',title=old['title'])
        checks=revised.get('integrity_checks',{})
        if not any(checks.get(key) is False for key in ('not_directory_page','not_digest_index','not_intro_only','not_unread_document_placeholder')):continue
        reason=('仅取得PDF查看器Loading占位，尚未读取链接文档，不能视为完整正文' if checks.get('not_unread_document_placeholder') is False else
                '只取得官方文章导语侧栏，不能视为承诺的完整正文' if checks.get('not_intro_only') is False else
                '多篇摘要及Read more链接组成摘要目录，不能视为单篇完整正文' if checks.get('not_digest_index') is False else
                '目录、分类、归档及机构资源页不能视为单篇完整正文')
        revised.update(published_at=document.get('published_at'),publisher=document.get('publisher',''),
                       author=document.get('author',''),acquisition_method=document.get('acquisition_method'))
        revised['metadata']={**document.get('metadata',{}),**revised.get('metadata',{}),
            'integrity_review':{'reason':reason,
                'prior_version':old['version'],'reviewed_at':datetime.now(timezone.utc).isoformat(),
                'network_requests':0,'prior_snapshot_preserved':True}}
        row=db.save_article(revised,validation_correction=True)
        record_processing(row)
        corrected.append({'article_id':row['id'],'url':row['url'],'prior_version':old['version'],
                          'current_version':row['version'],'integrity_status':row['integrity_status']})
    if corrected:db.log('已纠正目录页全文误判，保留旧版本及证据',details={'corrected':corrected,'network_requests':0})
    return {'corrected':corrected,'network_requests':0,'old_versions_preserved':True}
