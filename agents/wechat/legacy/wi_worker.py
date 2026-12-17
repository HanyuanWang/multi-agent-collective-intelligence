"""Persistent leases, resumable queues, interval scheduling and bounded retries."""
import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit, urlunsplit, parse_qsl, urlencode
from bs4 import BeautifulSoup
from psycopg.types.json import Jsonb
import wi_db as db
import wi_providers as providers

STOP=threading.Event()
WORKER_TOKEN=db.uid()
THREAD=None
LAST_SCOPE_SCHEDULE=0


def canonical(url):
    p=urlsplit(url.strip())
    if p.scheme not in ('http','https') or not p.hostname or p.username or p.password:
        raise ValueError('需要不含凭据的 HTTP(S) 链接')
    # Keep WeChat identity parameters; remove only known tracking parameters.
    excluded={'from','scene','chksm','clicktime','enterid','sessionid','subscene','isappinstalled'}
    query=sorted((k,v) for k,v in parse_qsl(p.query,keep_blank_values=True) if not k.startswith('utm_') and k not in excluded)
    return urlunsplit((p.scheme,p.netloc.lower(),p.path or '/',urlencode(query),''))


def submit(url, source_kind='wechat', store_content=True, source_id=None, refresh=False,allow_model=False):
    url=canonical(url)
    if source_kind=='wechat' and urlsplit(url).hostname!='mp.weixin.qq.com':
        raise ValueError('微信来源必须是 mp.weixin.qq.com 原文；官网请选择官网同步')
    key='url:'+hashlib.sha256((url+str(store_content)).encode()).hexdigest()
    if refresh: key+=':'+db.uid()
    return db.enqueue('acquire',{'url':url,'source_kind':source_kind,'store_content':store_content,'allow_model':allow_model},key,source_id)


def claim():
    with db.connection() as conn:
        conn.execute('''UPDATE jobs SET status=CASE WHEN attempts>=max_attempts THEN 'failed' ELSE 'retry_wait' END,
            business_state=CASE WHEN attempts>=max_attempts THEN 'FAILED' ELSE 'RUNNING' END,
            error='上次执行中断，租约到期后恢复',worker_token=NULL,lease_until=NULL,updated_at=now()
            WHERE status='running' AND lease_until<now()''')
        return conn.execute('''UPDATE jobs SET status='running',attempts=attempts+1,
            worker_token=%s,lease_until=now()+interval '5 minutes',updated_at=now()
            WHERE id=(SELECT id FROM jobs WHERE status IN ('queued','retry_wait') AND NOT paused AND available_at<=now()
                AND attempts<max_attempts ORDER BY
                CASE WHEN kind IN ('reference_refresh','reference_read','reference_feed_sync') THEN -6
                     WHEN kind='research_quality_snapshot' THEN -5
                     WHEN kind='article_search' THEN -4
                     WHEN kind='acquire' AND payload ? 'lead_id' AND COALESCE(payload->>'record_type','') NOT IN ('DOCUMENT_LINK','RESEARCH_MATERIAL') AND EXISTS (
                         SELECT 1 FROM article_leads body_lead
                         WHERE body_lead.id=jobs.payload->>'lead_id'
                           AND body_lead.metadata->>'record_type'='ARTICLE_LEAD') THEN -3
                     WHEN kind='acquire' AND payload ? 'lead_id' THEN 3
                     WHEN kind IN ('research_index','research_reclassify','research_verify') THEN -2
                     WHEN kind IN ('quality_entity','quality_funding') THEN -1
                     WHEN kind='scope_incremental' OR (kind='history_backfill' AND payload->>'run_kind'='incremental') THEN 0
                     WHEN kind IN ('document','extract','import') THEN 1
                     WHEN kind IN ('weread_read','acquire') AND payload->>'run_kind'='incremental' THEN 2
                     WHEN kind IN ('weread_read','acquire') THEN 3
                     WHEN kind IN ('history_backfill','official_snapshot_discover') THEN 4 WHEN kind='source_identity' THEN 5
                     WHEN kind='history_month' THEN 6 ELSE 7 END,
                created_at FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *''',
                (WORKER_TOKEN,)).fetchone()


def heartbeat(job_id, done):
    while not done.wait(30):
        try: db.one("UPDATE jobs SET lease_until=now()+interval '5 minutes' WHERE id=%s AND worker_token=%s AND status='running' RETURNING id",(job_id,WORKER_TOKEN))
        except Exception: pass


def save_and_extract(article,job):
    # Normalize timestamps returned by adapters before durable JSON storage.
    article=json.loads(json.dumps(article,ensure_ascii=False,default=str))
    try:row=db.save_article(article,job['id'])
    except Exception as failure:
        from wi_article_quality import record_attempt
        failed={**article,'error':'数据库文章写入失败：'+type(failure).__name__,
                'metadata':{**article.get('metadata',{}),'category':'database_write_failed'}}
        try:record_attempt(failed,job_id=job['id'],attempt_number=job.get('attempts'))
        except Exception:
            from wi_channels import sanitize
            path=db.ROOT/'runtime'/'article-storage-failures';path.mkdir(parents=True,exist_ok=True)
            (path/(job['id']+'-'+str(job.get('attempts',0))+'.json')).write_text(
                json.dumps(sanitize({'job_id':job['id'],'source_url':article.get('url'),
                    'failure_kind':'DATABASE_WRITE_FAILED','exception_type':type(failure).__name__,
                    'response_sha256':article.get('metadata',{}).get('response_sha256')}),ensure_ascii=False),encoding='utf-8')
        raise
    from wi_article_quality import record_article_quality
    record_article_quality(row['id'],attempted_document=article,job_id=job['id'],attempt_number=job.get('attempts'))
    if job.get('payload',{}).get('lead_id'):
        db.one('UPDATE article_leads SET article_id=%s WHERE id=%s RETURNING id',
               (row['id'],job['payload']['lead_id']))
    if job.get('payload',{}).get('collection_only'):
        return {'article_id':row['id'],'integrity_status':article['integrity_status'],
                'facts_added':0,'text_complete':bool(row['analysis_allowed']),
                'full_content_verified':row['integrity_status']=='FULL_VERIFIED',
                'collection_only':True,'business_state':'COMPLETED' if row['analysis_allowed'] else 'PARTIAL'}
    from wi_industry_store import enqueue_article
    enqueue_article(row['id'])
    facts=0
    from wi_article_quality import evaluate_eligibility
    eligibility=evaluate_eligibility(row)
    if row['analysis_allowed'] and eligibility.get('article_eligible') is not False:
        from wi_extract import extract
        result=extract({**row['document'],'id':row['id']})
        facts=db.save_extraction(row,result)
        db.log('结构化提取完成',job_id=job['id'],details={'facts_added':facts,'method':result.get('method')})
    from wi_processing import record_processing
    audit=record_processing(row,job)
    result={'article_id':row['id'],'integrity_status':article['integrity_status'],'facts_added':facts,
            'text_complete':bool(article.get('analysis_allowed')),
            'full_content_verified':article['integrity_status']=='FULL_VERIFIED',
            'source_kind':article.get('source_kind'),'source_url':article.get('url'),
            'acquisition_method':article.get('acquisition_method') or article.get('metadata',{}).get('provider'),
            'storage_authorized':article.get('metadata',{}).get('content_storage_allowed'),
            'template_status':audit['template_status'] if audit else 'NOT_IN_FROZEN_SCOPE',
            'article_eligible':eligibility.get('article_eligible'),
            'record_type':eligibility.get('record_type') or eligibility.get('kind')}
    if article['integrity_status'] not in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL'):
        result['business_state']='PARTIAL'
    return result


def acquire(job):
    from wi_acquisition_lock import public_body_lock
    with public_body_lock(job['payload']['url']):
        return _acquire_locked(job)


def _acquire_locked(job):
    from wi_acquisition import acquire_url
    from wi_runtime import consume_public_request
    payload=dict(job['payload']);allow_model=payload.pop('allow_model',False)
    if payload.get('collection_only'):
        from wi_acquisition import canonical_url
        canonical_target=canonical_url(payload['url'])
        cached=db.one('''SELECT id,integrity_status FROM articles WHERE url IN (%s,%s)
            AND analysis_allowed AND integrity_status IN ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL')
            AND duplicate_of IS NULL LIMIT 1''',(canonical_target,canonical_target.replace('https:','http:',1)))
        if cached:return {**cached,'article_id':cached['id'],'cache_reused_before_request':True,'network_requests':0,'facts_added':0,'collection_only':True}

    if payload.get('bounded_body_batch'):
        from wi_body_batch import reusable_receipt
        cached_result=reusable_receipt(job)
        if cached_result:return cached_result
    if (payload.get('snapshot_provenance') and payload.get('source_kind')=='official'
        and not payload.get('refresh') and payload.get('store_content',True)):
        from wi_acquisition import canonical_url
        cached=db.one('''SELECT * FROM articles WHERE url=%s AND source_kind='official'
            AND analysis_allowed AND duplicate_of IS NULL
            AND document->'metadata'->'content_storage_allowed'='true'::jsonb
            AND document->'metadata'->'offline_snapshot_reparse'='true'::jsonb LIMIT 1''',
            (canonical_url(payload['url']),))
        metadata=(cached or {}).get('document',{}).get('metadata',{})
        if (cached and cached['analysis_allowed'] and metadata.get('content_storage_allowed') is True
            and metadata.get('offline_snapshot_reparse') is True):
            from wi_processing import record_processing
            audit=record_processing(cached,job)
            return {'article_id':cached['id'],'integrity_status':cached['integrity_status'],'facts_added':0,
                'text_complete':True,'full_content_verified':cached['integrity_status']=='FULL_VERIFIED',
                'source_kind':'official','source_url':cached['url'],
                'acquisition_method':cached['document'].get('acquisition_method') or metadata.get('provider'),
                'storage_authorized':True,'template_status':audit['template_status'] if audit else 'NOT_IN_FROZEN_SCOPE',
                'processing_method':'reuse_verified_offline_snapshot','existing_article_reused':True,
                'new_article':False,'cache_reused_before_request':True,'network_requests':0,'request_sent':False,
                'transport_receipt':{'http_status':None,'response_type':None,'channel_id':'local_processing',
                    'source_url':cached['url'],'cache_reused_before_request':True,'network_requests':0}}
    if payload.get('snapshot_provenance') and payload.get('source_kind')=='official':
        from wi_official_fallback import is_article_candidate
        if not is_article_candidate(payload['url']):
            # Preserve the original job/candidate evidence after parser upgrades.
            # A navigation link is never fetched or counted as a full article.
            if payload.get('directory_id'):
                db.one("UPDATE directory_articles SET processing_status='BLOCKED',relevance_reason=%s WHERE id=%s RETURNING id",
                       ('该链接是目录、分页或订阅导航，保留线索但不作为单篇正文采集',payload['directory_id']))
            return {'delivery_status':'PARTIAL','source_kind':'official','source_url':payload['url'],
                    'text_complete':False,'full_content_verified':False,'request_sent':False,
                    'reason':'目录、分页或订阅导航不属于单篇正文；保留候选与任务证据，未发网络请求'}
    from wi_channels import channel_for_job
    channel=channel_for_job(job)
    host=urlsplit(payload['url']).hostname or ''
    consume_public_request(channel,host=host)
    article=acquire_url(**{k:payload[k] for k in ('url','source_kind','store_content') if k in payload})
    unread_title=str(article.get('title') or '').strip()
    partial_without_title=(article.get('integrity_status')=='PARTIAL_CONTENT'
        and (not unread_title or re.match(r'^https?://',unread_title,re.I)))
    if article.get('integrity_status') in ('TITLE_ONLY','PARSE_FAILED','ACCESS_RESTRICTED') or partial_without_title:
        known_title=payload.get('title')
        if not known_title and payload.get('lead_id'):
            known=db.one('SELECT title FROM article_leads WHERE id=%s',(payload['lead_id'],))
            known_title=(known or {}).get('title')
        if known_title:
            article.setdefault('metadata',{})['response_page_title']=article.get('title','')
            article['title']=known_title
    for key in ('original_wechat_url','attribution_statement','publisher','account_name_hint',
                'search_observation_id','account_attribution_status','record_type','research_material_type',
                'original_source_url','research_material_evidence'):
        if payload.get(key):article.setdefault('metadata',{}).setdefault(key,payload[key])
    if not article.get('publisher') and payload.get('publisher'):article['publisher']=payload['publisher']
    if payload.get('source_kind')!='wechat' and payload.get('store_content',True):
        from wi_body_recovery import recover_embedded_pdf
        article=recover_embedded_pdf(article)
    article['allow_model']=allow_model
    result=save_and_extract(article,job)
    from wi_channels import record_http_result,ChannelBlocked
    meta=article.get('metadata',{})
    result['transport_receipt']={'http_status':meta.get('http_status'),'response_type':meta.get('content_type'),
        'checked_at':article.get('collected_at'),'channel_id':channel,'source_url':payload['url'],
        'cache_reused_before_request':False}
    if meta.get('http_status'):
        category=meta.get('restriction_category','')
        if not category and article['integrity_status']=='ACCESS_RESTRICTED' and meta['http_status']==200:
            category='access_restricted'
        observed=record_http_result(channel,meta['http_status'],meta.get('content_type',''),
            retry_after=meta.get('retry_after') or None,host=host,category=category,
            evidence={'article_id':result['article_id'],'integrity_status':article['integrity_status'],
                      'actual_acquisition_method':'public_url','failure_stage':meta.get('failure_stage')})
        if observed['state'] in ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED'):
            raise ChannelBlocked(channel,observed['state'],article.get('error') or observed['reason'],
                observed.get('retry_at'),observed.get('next_allowed_condition',''),host)
    state=article['integrity_status']
    if state in ('PARSE_FAILED','ACCESS_RESTRICTED'):
        reason=(article.get('error','')+' '+json.dumps(article.get('integrity_checks',{}),ensure_ascii=False))[:1500]
        raise ValueError(('访问受限：' if state=='ACCESS_RESTRICTED' else '正文解析失败：')+reason)
    return result


def discover_source(job):
    from wi_acquisition import discover, fetch_public, parse_document
    source=db.one('SELECT * FROM sources WHERE id=%s',(job['source_id'],)) if job.get('source_id') else None
    p=job['payload']; kind=source['kind'] if source else p.get('kind','wechat')
    if source and source['capabilities'].get('preferred_provider')=='weread':
        channel=db.one("SELECT * FROM collection_channels WHERE channel_id='weread'")
        if channel and channel['state'] in ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED'):
            return queue_source_public_search(source,job)
        return weread_list({**job,'payload':{**p,'book_id':source['identity_evidence'].get('book_id'),'latest':True}})
    if kind=='wechat':return queue_source_public_search(source,job)
    store=source['store_content'] if source else p.get('store_content',True)
    entries=[]
    if kind=='official':
        from wi_runtime import consume_public_request
        consume_public_request('official_articles',host=urlsplit(source['url']).hostname)
        fetched=fetch_public(source['url'],respect_robots=True)
        final=fetched['url']
        soup=BeautifulSoup(fetched['text'],'html.parser')
        host=urlsplit(final).hostname
        seen=set()
        for a in soup.select('a[href]'):
            candidate=urljoin(final,a.get('href',''))
            if urlsplit(candidate).scheme not in ('http','https'): continue
            url=canonical(candidate)
            parsed=urlsplit(url)
            if parsed.hostname!=host or url in seen: continue
            seen.add(url)
            # Article shapes only; persist all matches, no batch-size task cap.
            if re.search(r'/(?:articles?|posts?|news|insights?|research|blog|press)[^?#]*[/_-][\w-]{3,}|/\d{4}/\d{2}/|/\d{3,}(?:\.html)?$',parsed.path,re.I):
                entries.append({'url':url})
    elif kind in ('rss','authorized_api'):
        if kind=='rss' and source and source['url'] and source['url']!=os.getenv('WI_WERSS_FEED_URL'):
            from wi_runtime import consume_public_request
            consume_public_request('public_rss',host=urlsplit(source['url']).hostname)
            raw=fetch_public(source['url'],respect_robots=True)
            entries=providers.rss_entries(raw['body'])
        else:
            entries=providers.configured_discover(kind,p.get('query',''),source['account_name'] if source else p.get('account',''))
    else:
        from wi_runtime import consume_public_request
        consume_public_request('public_wechat',host='www.bing.com')
        query=p.get('query') or (source['account_name'] or source['name'])
        entries=discover(query,source['account_name'] if source else p.get('account',''),limit=100)
    queued=[]
    for entry in entries:
        url=entry.get('url') or entry.get('source_url')
        if not url: continue
        article_kind='wechat' if urlsplit(url).hostname=='mp.weixin.qq.com' else 'official'
        # RSS-provided full HTML is an explicit authorized bridge route.
        if entry.get('html') and kind in ('rss','authorized_api'):
            doc=parse_document(entry['html'],url,source_kind=article_kind,format='html',title=entry.get('title',''))
            doc['acquisition_method']='authorized_'+kind
            doc['published_at']=doc.get('published_at') or entry.get('published_at')
            if not store:
                doc.update(html='',markdown='',paragraphs=[],analysis_allowed=False,integrity_status='TITLE_ONLY')
            save_and_extract(doc,job)
        else:
            item=submit(url,article_kind,store,job.get('source_id'))
            queued.append(item['id'])
    if not entries:
        raise ValueError('本轮未发现可核实的新文章链接；不代表来源没有发布内容')
    return {'discovered':len(entries),'queued':len(queued),'job_ids':queued}


def queue_source_public_search(source,job):
    """A paused account adapter cannot block an independent public search."""
    from wi_article_search import create_campaign,ensure_shard
    moment=datetime.now(timezone.utc);p=job['payload'];source_id=(source or {}).get('id')
    subject=p.get('query') or (source or {}).get('account_name') or (source or {}).get('name') or p.get('account')
    if not subject:raise ValueError('公开文章检索需要来源名或检索主题，不要求账号唯一标识')
    campaign=db.one("SELECT * FROM article_search_campaigns WHERE parameters->>'source_monitor_id'=%s ORDER BY created_at DESC LIMIT 1",(source_id,)) if source_id else None
    if not campaign:campaign=create_campaign(parameters={'source_monitor_id':source_id,'article_first':True,
        'identity_not_required':True,'weread_hold_unchanged':True})
    start=moment.replace(day=1,hour=0,minute=0,second=0,microsecond=0)
    member=db.one('SELECT id FROM scope_members WHERE source_id=%s LIMIT 1',(source_id,)) if source_id else None
    shard=ensure_shard(campaign['id'],subject,start,moment,path='B',account_id=(member or {}).get('id'),
        provider='bing_public_rss',cursor={'monitor_day':moment.date().isoformat()})
    item=db.enqueue('article_search',{'shard_id':shard['id'],'channel_id':'article_search'},'article-search:'+shard['id'])
    return {'delivery_status':'PARTIAL','request_sent':False,'source_check_executed':False,
        'source_public_search_job_id':item['id'],'shard_id':shard['id'],'discovered':0,
        'reason':'账号通道与公开检索分开；新任务须真实执行后才能产生文章结果','weread_requests_sent':0}


def weread_list(job):
    from wi_weread import list_articles
    p=job['payload']
    result=list_articles(p['book_id'],offset=p.get('offset',0),count=20,
                         latest=p.get('latest',True),manual_probe=p.get('manual_probe',False))
    ids=[]
    for row in result['articles']:
        review=row['review_id']
        payload={**row,'manual_probe':p.get('manual_probe',False)}
        item=db.enqueue('weread_read',payload,'weread-body:'+review,job.get('source_id'))
        ids.append(item['id'])
    if result.get('has_more') and not p.get('latest',True):
        offset=result['next_offset']
        # Each continuation is durable; batch size is never a total task cap.
        continuation={**p,'offset':offset}
        db.enqueue('weread_list',continuation,'weread-page:'+p.get('run_id',job['id'])+':'+str(offset),job.get('source_id'))
    return {'discovered':len(ids),'job_ids':ids,'coverage':result['coverage'],
            'history_complete':result.get('history_complete',False)}


def weread_read(job):
    from wi_weread import acquire
    p=job['payload']
    cached=db.one('''SELECT * FROM articles WHERE document->'metadata'->>'weread_review_id'=%s
        AND analysis_allowed AND duplicate_of IS NULL ORDER BY collected_at DESC LIMIT 1''',(p['review_id'],))
    if cached and not p.get('refresh'):
        from wi_runtime import config
        age=(datetime.now(timezone.utc)-cached['last_checked_at']).total_seconds()
        if age<int(config()['historical_recheck_days'])*86400:
            return save_and_extract(cached['document'],job)
    doc=acquire(p['review_id'],book_id=p.get('book_id',''),url=p.get('url',''),manual_probe=p.get('manual_probe',False))
    doc['title']=doc.get('title') or p.get('title','')
    doc['publisher']=doc.get('publisher') or p.get('publisher','')
    doc['published_at']=doc.get('published_at') or p.get('published_at')
    return save_and_extract(doc,job)


def run_job(job):
    from wi_channels import CURRENT_JOB
    request_context=CURRENT_JOB.set(job['id'])
    done=threading.Event()
    keeper=threading.Thread(target=heartbeat,args=(job['id'],done),daemon=True);keeper.start()
    db.log('开始执行任务',job_id=job['id'],details={'kind':job['kind'],'attempt':job['attempts']})
    try:
        if job['kind'] in ('quality_entity','quality_funding'):
            from wi_verification import quarantine_quality_job
            if quarantine_quality_job(job):
                db.log('质量隔离暂停核验任务；未发起联网请求',job_id=job['id'],details={'status':'QUARANTINED_QUALITY','checkpoint_preserved':True})
                return
        if job['kind'] in ('reference_refresh','reference_read','reference_feed_sync'):
            from wi_reference_refresh import prepare_local_resume
            job=prepare_local_resume(job)
        from wi_recovery import channel_guard,capture_result
        active_channel,active_host=channel_guard(job)
        if job['kind']=='research_quality_snapshot':
            import wi_research_quality as quality
            from wi_research_overview_snapshot import refresh
            result=refresh(job,quality.overview_background,sql_fingerprint=quality.overview_snapshot_fingerprint(),
                source_sha256=hashlib.sha256((db.ROOT/'wi_research_quality.py').read_bytes()).hexdigest())
        elif job['kind']=='alphapai_history':
            from wi_alphapai import history_page
            result=history_page(job)
        elif job['kind']=='acquire': result=acquire(job)
        elif job['kind']=='research_reclassify':
            from wi_industry_store import run_batch
            result=run_batch(job)
        elif job['kind']=='research_index':
            from wi_industry_store import run_index
            result=run_index(job)
        elif job['kind']=='research_verify':
            from wi_industry_store import run_verification
            result=run_verification(job)
        elif job['kind']=='reference_feed_sync':
            from wi_reference_feed import run_feed_sync
            result=run_feed_sync(job)
        elif job['kind']=='reference_refresh':
            from wi_reference_refresh import run_refresh
            result=run_refresh(job)
        elif job['kind']=='reference_read':
            from wi_reference_refresh import run_read
            result=run_read(job)
        elif job['kind']=='article_search':
            from wi_article_search import run_search_job
            result=run_search_job(job)
        elif job['kind'] in ('quality_entity','quality_funding'):
            from wi_verification import run_verification_job
            result=run_verification_job(job)
        elif job['kind']=='discover': result=discover_source(job)
        elif job['kind']=='weread_list': result=weread_list(job)
        elif job['kind']=='weread_read': result=weread_read(job)
        elif job['kind']=='history_backfill':
            from wi_history import run_history_job
            result=run_history_job(job)
        elif job['kind']=='history_month':
            from wi_history import run_month_job
            result=run_month_job(job)
        elif job['kind']=='scope_incremental':
            from wi_history import run_incremental_job
            result=run_incremental_job(job)
        elif job['kind']=='source_identity':
            from wi_identity import run_identity_job
            result=run_identity_job(job)
        elif job['kind']=='fallback_discover':
            from wi_fallback import run_fallback_job
            result=run_fallback_job(job)
        elif job['kind']=='official_snapshot_discover':
            from wi_official_fallback import run_snapshot_job
            result=run_snapshot_job(job)
        elif job['kind']=='import':
            from wi_acquisition import import_file
            path=(db.ROOT/'uploads'/job['payload']['file']).resolve()
            if not path.is_relative_to((db.ROOT/'uploads').resolve()): raise ValueError('非法文件路径')
            result=save_and_extract(import_file(job['payload']['filename'],path.read_bytes(),
                url=job['payload'].get('url',''),store_content=job['payload'].get('store_content',True)),job)
        elif job['kind']=='document': result=save_and_extract(job['payload']['document'],job)
        elif job['kind']=='extract':
            row=db.one('SELECT * FROM articles WHERE id=%s',(job['payload']['article_id'],))
            row['document']['allow_model']=job['payload'].get('allow_model',False) and row['source_kind']!='manual'
            result=save_and_extract(row['document'],job)
        else: raise ValueError('未知任务类型')
        if result.get('status') in ('QUARANTINED_QUALITY','QUALITY_REVIEW_REQUIRED'):return
        result=capture_result(job,result,active_channel,active_host)
        state=result.get('delivery_status') or result.get('business_state') or ('PARTIAL' if result.get('template_status')=='PARTIAL' else 'COMPLETED')
        status={'BLOCKED':'blocked','FAILED':'failed','PAUSED_BUDGET':'paused_budget','RUNNING':'partial','PARTIAL':'partial'}.get(state,'completed')
        if state=='FAILED' and result.get('retryable') and job['attempts']<job['max_attempts']:
            state='RUNNING';status='retry_wait'
            db.one("UPDATE jobs SET available_at=now()+(%s * interval '1 second') WHERE id=%s RETURNING id",
                   (min(3600,30*2**job['attempts']),job['id']))
        error=result.get('blocking_reason') or result.get('reason') or result.get('error') or ''
        if not isinstance(error,str):error=json.dumps(error,ensure_ascii=False)
        db.one("UPDATE jobs SET status=%s,business_state=%s,result=%s,error=%s,blocked_state='',blocked_condition='',resume_after=NULL,lease_until=NULL,updated_at=now() WHERE id=%s AND worker_token=%s RETURNING id",(status,state,Jsonb(result),error,job['id'],WORKER_TOKEN))
        from wi_runtime import mark_monitor
        mark_monitor(job,state,result)
        actual_attempt=db.one('SELECT network_attempts FROM jobs WHERE id=%s',(job['id'],))
        actual_checked=(actual_attempt or {}).get('network_attempts',0)>job.get('network_attempts',0)
        actual_content=bool(result.get('text_complete') or result.get('discovered',0))
        if job.get('source_id') and actual_checked and actual_content and state not in ('BLOCKED','PAUSED_BUDGET','FAILED'):
            db.one("UPDATE sources SET last_success_at=now(),last_checked_at=now(),last_error='' WHERE id=%s RETURNING id",(job['source_id'],))
            if result.get('integrity_status') in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL'):
                db.one('UPDATE sources SET capabilities=capabilities || %s WHERE id=%s RETURNING id',
                       (Jsonb({'full_text':result['integrity_status'],'last_body_success_at':datetime.now(timezone.utc).isoformat()}),job['source_id']))
        db.log('任务完成',job_id=job['id'],details=result)
    except Exception as exc:
        from wi_acquisition_lock import AcquisitionBusy
        if isinstance(exc,AcquisitionBusy):
            db.one('''UPDATE jobs SET status='retry_wait',business_state='RUNNING',attempts=GREATEST(0,attempts-1),
                available_at=now()+(%s * interval '1 second'),lease_until=NULL,error=%s,updated_at=now()
                WHERE id=%s AND worker_token=%s RETURNING id''',(exc.retry_seconds,str(exc),job['id'],WORKER_TOKEN))
            db.log('本地同URL采集正在执行；保留检查点与请求额度，稍后有限重试',job_id=job['id'],details={'request_sent':False,'local_url_contention':True,'retry_seconds':exc.retry_seconds})
            return
        from wi_channels import ChannelBlocked,mark_job_blocked,sanitize
        if isinstance(exc,ChannelBlocked) or getattr(exc,'channel_state','') in ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED'):
            if not isinstance(exc,ChannelBlocked):
                exc=ChannelBlocked(getattr(exc,'channel_id',None) or job.get('channel_id') or 'weread',
                    getattr(exc,'channel_state'),str(exc),getattr(exc,'retry_at',None),
                    getattr(exc,'next_allowed_condition',''),getattr(exc,'host',''),
                    admission_blocked=getattr(exc,'admission_blocked',False))
            mark_job_blocked(job['id'],exc)
            from wi_runtime import mark_monitor
            mark_monitor(job,exc.business_state,{'channel_state':exc.channel_state,'channel_id':exc.channel_id,
                'reason':str(exc),'checkpoint_preserved':True})
            db.log('通道暂停：'+exc.channel_state+' '+str(exc),'warning',job['id'],
                {'channel_id':exc.channel_id,'state':exc.channel_state,'retry_at':str(exc.retry_at) if exc.retry_at else None,
                 'next_allowed_condition':exc.next_allowed_condition,'payload_preserved':True})
            return
        # Keep errors useful without leaking credentials or opaque upstream payloads.
        message=sanitize(str(exc))[:1800]
        terminal=getattr(exc,'stop_requests',False) or job['attempts']>=job['max_attempts'] or any(s in message for s in ('访问受限','尚未确认第三方数据授权','未配置','robots'))
        delay=min(3600,30*2**job['attempts'])
        needs_login=getattr(exc,'category','')=='auth_expired'
        business_state=getattr(exc,'business_state',None) or ('BLOCKED' if getattr(exc,'stop_requests',False) or needs_login else 'FAILED' if terminal else 'RUNNING')
        status='paused_budget' if business_state=='PAUSED_BUDGET' else 'needs_login' if needs_login else 'blocked' if business_state=='BLOCKED' else 'failed' if terminal else 'retry_wait'
        db.one('''UPDATE jobs SET status=%s,business_state=%s,error=%s,available_at=now()+(%s * interval '1 second'),
            lease_until=NULL,updated_at=now() WHERE id=%s AND worker_token=%s RETURNING id''',
            (status,business_state,message,delay,job['id'],WORKER_TOKEN))
        from wi_runtime import mark_monitor
        mark_monitor(job,business_state,{'error':message})
        if job.get('source_id'):
            db.one('UPDATE sources SET last_checked_at=now(),last_error=%s WHERE id=%s RETURNING id',(message,job['source_id']))
        db.log('任务受限或失败：'+message,'warning',job['id'])
    finally:
        done.set()
        CURRENT_JOB.reset(request_context)
        if job['kind'] in ('quality_entity','quality_funding') and job.get('payload',{}).get('run_id'):
            try:
                from wi_verification import refresh_run
                refresh_run(job['payload']['run_id'])
            except Exception as refresh_error:
                db.log('核验批次状态待下次重算：'+type(refresh_error).__name__,'warning',job['id'])


def schedule():
    global LAST_SCOPE_SCHEDULE
    if time.monotonic()-LAST_SCOPE_SCHEDULE>60:
        from wi_channels import sync_status
        sync_status()
        from wi_quality_schedule import schedule_quality_incremental
        schedule_quality_incremental()
        from wi_runtime import schedule_scope,settle_nonfetch_shards
        schedule_scope()
        settle_nonfetch_shards()
        from wi_official_fallback import seed_snapshot_jobs,seed_catalog_refresh_jobs
        snapshots=seed_snapshot_jobs()
        catalogs=seed_catalog_refresh_jobs()
        if snapshots['queued'] or catalogs['queued']:
            db.log('官网备用采集已入持久队列；目录候选不等于完整正文',details={
                'snapshot_jobs':snapshots['queued'],'catalog_refresh_jobs':catalogs['queued'],
                'weread_requests_sent':0,'directory_complete':False})
        from wi_industry_store import schedule_incremental
        schedule_incremental()
        from wi_research_overview_snapshot import ensure_refresh_job
        from wi_research_quality import overview_snapshot_fingerprint
        ensure_refresh_job(sql_fingerprint=overview_snapshot_fingerprint(),reason='persistent_worker_schedule')
        LAST_SCOPE_SCHEDULE=time.monotonic()
    with db.connection() as conn:
        for source in conn.execute('SELECT * FROM sources WHERE enabled AND next_run_at<=now() FOR UPDATE SKIP LOCKED').fetchall():
            key='schedule:'+source['id']+':'+source['next_run_at'].isoformat()
            conn.execute('''INSERT INTO jobs(id,kind,payload,dedupe_key,source_id) VALUES(%s,'discover',%s,%s,%s)
                ON CONFLICT(dedupe_key) DO NOTHING''',(db.uid(),Jsonb({'query':source['name']}),key,source['id']))
            conn.execute("UPDATE sources SET next_run_at=now()+(interval_minutes * interval '1 minute') WHERE id=%s",(source['id'],))


def loop():
    while not STOP.is_set():
        try:
            schedule()
            job=claim()
            if job: run_job(job)
            else: STOP.wait(2)
        except Exception as exc:
            try: db.log('后台服务异常：'+type(exc).__name__,'error')
            except Exception: pass
            STOP.wait(5)


def start():
    global THREAD
    if THREAD and THREAD.is_alive(): return
    STOP.clear(); THREAD=threading.Thread(target=loop,name='wechat-agent-worker',daemon=True);THREAD.start()
