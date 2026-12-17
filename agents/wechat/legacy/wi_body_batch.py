"""Bounded public body jobs, isolated from the global discovery scheduler.

Plan is read-only. Explicit run executes an immutable selection of existing jobs.
No channel is enabled, no budget raised, no failed/paused job reset.
"""
from __future__ import annotations
import argparse,hashlib,json,re,sys,time
from collections import Counter
from contextlib import contextmanager
from datetime import datetime,timezone,timedelta
from pathlib import Path
from urllib.parse import urlsplit
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_channels as channels
from wi_acquisition import canonical_url,is_directory_url

VERSION='bounded-body-1'
PUBLIC_CHANNELS={'article_body','official_articles'}
PUBLIC_HOLD_CHANNELS=PUBLIC_CHANNELS|{'official_identity','verification_reads','public_wechat','public_rss'}
SAFE_PAYLOAD_KEYS=('url','source_kind','channel_id','title','search_title','search_snippet','lead_id','record_type','refresh','store_content','priority','research_priority')


def stamp():return datetime.now(timezone.utc).isoformat()
def _dump(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+'.'+db.uid()+'.tmp')
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    temporary.replace(path)


@contextmanager
def read():
    with db.connection() as c:
        c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        c.execute("SET LOCAL statement_timeout='10s'");c.execute("SET LOCAL lock_timeout='2s'")
        yield c


def priority(job):
    p=job['payload'];text=' '.join(str(p.get(k) or '') for k in ('title','search_title','search_snippet'))
    explicit=p.get('research_priority') or p.get('priority')
    if explicit in ('P0','P1'):return explicit,'existing_explicit_priority'
    if re.search(r'市场规模|市场增长|营收|收入|ARR\b|利润|成本|性能|[Bb]enchmark|基准测试|融资|估值|产能|交付量|客户数量|market size|revenue|earnings|funding|pricing',text,re.I):
        return 'P0','metadata_quantitative_candidate; not a verified claim'
    if re.search(r'技术路线|产业链|竞争格局|瓶颈|架构|研究报告|深度|综述|比较|benchmark|architecture|research|analysis',text,re.I):
        return 'P1','metadata_technical_research_candidate; not a verified claim'
    return 'P2','other_existing_body_candidate'


def policy_snapshot(c):
    return {'channels':{r['channel_id']:r for r in c.execute('SELECT * FROM collection_channels').fetchall()},
       'holds':c.execute('SELECT * FROM channel_host_holds').fetchall(),
       'counters':{r['channel_id']:r for r in c.execute("SELECT * FROM channel_budget_counters WHERE day_bj=(now() AT TIME ZONE 'Asia/Shanghai')::date").fetchall()},
       'moment':c.execute('SELECT now() moment').fetchone()['moment']}


def admission(job,snapshot):
    p=job.get('payload') or {};moment=snapshot['moment']
    if job.get('kind')!='acquire':return 'NOT_PUBLIC_BODY_JOB'
    if job.get('paused') or job.get('blocked_state'):return 'TASK_PAUSED_OR_BLOCKED'
    if job.get('attempts',0)>=job.get('max_attempts',3):return 'MAX_ATTEMPTS'
    if job.get('resume_after') and job['resume_after']>moment:return 'RETRY_AT_NOT_DUE'
    if job.get('available_at') and job['available_at']>moment:return 'NOT_DUE'
    try:url=canonical_url(p.get('url',''));host=urlsplit(url).hostname or ''
    except Exception:return 'INVALID_URL'
    if host in ('mp.weixin.qq.com','weread.qq.com') or p.get('source_kind')=='wechat':return 'WECHAT_CHANNEL_PAUSED'
    if not p.get('store_content',True):return 'METADATA_PERMISSION_ONLY'
    if p.get('refresh'):return 'EXPLICIT_REFRESH_OUT_OF_SCOPE'
    if is_directory_url(url):return 'DIRECTORY_URL_NOT_ARTICLE'
    if p.get('record_type') in ('DISCOVERY_PAGE','PRODUCT_LANDING','PROFILE_PAGE'):return 'NON_ARTICLE_RECORD'
    if p.get('record_type')=='UNCLASSIFIED_PAGE' and not job.get('article_known'):return 'UNCLASSIFIED_DISCOVERY_DEFERRED'
    channel=channels.channel_for_job(job)
    if channel not in PUBLIC_CHANNELS:return 'CHANNEL_OUT_OF_SCOPE'
    policy=snapshot['channels'].get(channel)
    if not policy:return 'CHANNEL_UNCONFIGURED'
    # Deliberately do not probe RATE_LIMITED channels even after their retry_at.
    if policy['state']=='RATE_LIMITED':return 'CHANNEL_RATE_LIMITED'
    if channels._blocked(policy,channel,moment=moment):return 'CHANNEL_'+policy['state']
    budget=snapshot['counters'].get(channel,{})
    if policy.get('daily_limit') is not None and budget.get('used',0)>=policy['daily_limit']:return 'LOCAL_QUOTA_EXHAUSTED'
    bare=host.removeprefix('www.')
    for hold in snapshot['holds']:
        if hold['channel_id'] not in PUBLIC_HOLD_CHANNELS or hold['host'].removeprefix('www.')!=bare:continue
        if hold['state'] in ('AUTH_REQUIRED','RATE_LIMITED','UNCONFIGURED'):return 'HOST_'+hold['state']
        if hold['channel_id']==channel and channels._blocked(hold,channel,host,moment):return 'HOST_'+hold['state']
    return ''


def plan(limit=12,max_scan=15000,max_priority='P1'):
    if not 1<=limit<=50 or not 1<=max_scan<=20000:raise ValueError('Batch limit 1..50, scan limit 1..20000')
    if max_priority not in ('P0','P1','P2'):raise ValueError('Invalid max_priority')
    with read() as c:
        rows=c.execute("""SELECT j.id,j.kind,j.status,j.attempts,j.max_attempts,j.paused,j.available_at,j.resume_after,j.blocked_state,j.created_at,a.id IS NOT NULL AS article_known,
          (a.analysis_allowed AND a.integrity_status IN ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL')) AS stored_complete_candidate,
          jsonb_build_object('url',j.payload->'url','source_kind',j.payload->'source_kind','channel_id',j.payload->'channel_id',
          'title',COALESCE(j.payload->'title',to_jsonb(l.title)),'search_title',j.payload->'search_title',
          'search_snippet',COALESCE(j.payload->'search_snippet',to_jsonb(left(l.snippet,1600))),
          'lead_id',j.payload->'lead_id','record_type',COALESCE(j.payload->'record_type',l.metadata->'record_type'),'refresh',j.payload->'refresh',
          'store_content',COALESCE(j.payload->'store_content','true'::jsonb),'priority',j.payload->'priority',
          'research_priority',j.payload->'research_priority') AS payload
          FROM jobs j LEFT JOIN article_leads l ON l.id=j.payload->>'lead_id' LEFT JOIN articles a ON a.url=j.payload->>'url' AND a.duplicate_of IS NULL
          WHERE j.kind='acquire' AND j.status IN ('queued','retry_wait') ORDER BY j.created_at,j.id LIMIT %s""",(max_scan,)).fetchall()
        snapshot=policy_snapshot(c)
    # Projection below never writes arbitrary adapter payload or credentials to disk.
    selected=[];skipped=Counter();seen={};duplicates=[]
    for row in rows:
        if not row['payload'].get('record_type') and not row.get('article_known'):
            from wi_article_search import normalize_result
            candidate=normalize_result({'url':row['payload'].get('url'),'title':row['payload'].get('title')})
            if candidate:row['payload']['record_type']=candidate['record_type']
        reason=admission(row,snapshot)
        if reason:skipped[reason]+=1;continue
        if row.get('stored_complete_candidate') and not reusable_receipt(row):
            skipped['EXISTING_BODY_NEEDS_ROLE_OR_PERMISSION_REVIEW']+=1;continue
        url=canonical_url(row['payload']['url']);level,why=priority(row)
        if level>max_priority:skipped['LOWER_PRIORITY']+=1;continue
        if url in seen:
            duplicates.append({'job_id':row['id'],'same_url_as':seen[url]});continue
        seen[url]=row['id'];selected.append({'job_id':row['id'],'url':url,'host':urlsplit(url).hostname,'priority':level,
            'priority_reason':why,'title':str(row['payload'].get('title') or '')[:300],'created_at':row['created_at'],
            'article_known':row.get('article_known',False),'record_type':row['payload'].get('record_type'),'channel_id':channels.channel_for_job(row),'attempts':row['attempts'],'max_attempts':row['max_attempts']})
    selected.sort(key=lambda r:(not r['article_known'],r['priority'],r['created_at'],r['job_id']))
    # Interleave hosts within a priority class to avoid one publisher monopolizing a batch.
    fair=[];last_host=''
    while selected and len(fair)<limit:
        top=(selected[0]['article_known'],selected[0]['priority']);i=next((i for i,r in enumerate(selected) if (r['article_known'],r['priority'])==top and r['host']!=last_host),0)
        picked=selected.pop(i);fair.append(picked);last_host=picked['host']
    return {'schema_version':VERSION,'batch_id':db.uid(),'created_at':stamp(),'database_schema':db.SCHEMA,
       'mode':'PLAN_ONLY','plan_only_metrics':{'network_requests':0,'business_rows_written':0},'max_jobs':limit,'max_priority':max_priority,
       'scanned':len(rows),'scan_limit_reached':len(rows)==max_scan,'eligible_unique':len(selected)+len(fair),
       'skipped':dict(skipped),'duplicate_jobs_preserved':duplicates,'jobs':fair,'receipts':[]}


def current_article(url):
    return db.one("""SELECT a.* FROM articles a WHERE a.duplicate_of IS NULL AND (a.url=%s OR EXISTS
      (SELECT 1 FROM article_aliases x WHERE x.article_id=a.id AND x.url=%s)) ORDER BY a.last_checked_at DESC LIMIT 1""",(url,url))


def stored_complete(row):
    return bool(row and row.get('analysis_allowed') and row.get('integrity_status') in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL')
                and str((row.get('document') or {}).get('markdown') or '').strip())


def effective_eligibility(row):
    """Read append-only role reviews only for this exact current document/policy."""
    from wi_article_quality import digest,eligibility_policy_version,evaluate_eligibility
    with read() as c:
        reviewed=c.execute("""SELECT * FROM article_eligibility_reviews WHERE article_id=%s AND article_version=%s
          AND document_hash=%s AND reviewer_version=%s ORDER BY reviewed_at DESC,id DESC LIMIT 1""",
          (row['id'],row['version'],digest(row['document']),eligibility_policy_version())).fetchone()
    if reviewed:
        original=str(row['document'].get('markdown') or '')+'\n'+'\n'.join(str(p.get('text') or '') for p in row['document'].get('paragraphs',[]))
        if reviewed['article_eligible'] is True and (not reviewed['evidence_quotes'] or any(q not in original for q in reviewed['evidence_quotes'])):
            return evaluate_eligibility(row)
        return reviewed
    return evaluate_eligibility(row)


def strict_complete(row):
    if not stored_complete(row):return False
    from wi_article_quality import assess_article
    return bool(assess_article(row)['text_complete'] and effective_eligibility(row)['article_eligible'] is True)


def reusable_receipt(job):
    """No new acquisition/verification is implied by reusing a lawful stored body."""
    p=job['payload']
    if p.get('refresh') or not p.get('store_content',True):return None
    row=current_article(canonical_url(p['url']))
    if not stored_complete(row):return None
    with read() as c:
        ok=c.execute("""SELECT 1 FROM article_versions v WHERE article_id=%s AND version=%s AND content_hash=%s
          AND NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type='ARTICLE' AND s.record_id=%s AND s.quality_status IN ('QUARANTINED','REMOVED'))
          AND NOT EXISTS(SELECT 1 FROM research_documents d JOIN corpus_record_state s ON s.record_type='DOCUMENT' AND s.record_id=d.id
              WHERE d.source_article_id=%s AND d.source_version=%s AND s.quality_status IN ('QUARANTINED','REMOVED'))""",
          (row['id'],row['version'],row['content_hash'],row['id'],row['id'],row['version'])).fetchone()
    if not ok:return None
    from wi_article_quality import assess_article,evaluate_eligibility
    quality=assess_article(row);eligibility=effective_eligibility(row)
    if not quality['text_complete'] or eligibility['article_eligible'] is not True:return None
    return {'article_id':row['id'],'article_version':row['version'],'article_content_hash':row['content_hash'],
        'integrity_status':row['integrity_status'],'text_complete':True,'full_content_verified':quality['quality_level']==1,
        'article_eligible':True,'source_url':row['url'],'source_kind':row['source_kind'],'facts_added':0,
        'existing_article_reused':True,'new_article':False,'new_complete_body':False,'cache_reused_before_request':True,
        'network_requests':0,'request_sent':False,'processing_method':'reuse_existing_authorized_complete_body',
        'quality_basis':{'permission_state':quality['permission_state'],'eligibility_reason':eligibility['reason']},
        'transport_receipt':{'http_status':None,'response_type':None,'channel_id':'local_processing','source_url':row['url'],
                             'cache_reused_before_request':True,'network_requests':0}}


def claim_one(job_id):
    import wi_worker as worker
    with db.connection() as c:
        c.execute("SET LOCAL statement_timeout='10s'");c.execute("SET LOCAL lock_timeout='2s'")
        row=c.execute('SELECT * FROM jobs WHERE id=%s FOR UPDATE SKIP LOCKED',(job_id,)).fetchone()
        if not row:return None,'MISSING_OR_LOCKED'
        row['article_known']=bool(c.execute('SELECT 1 FROM articles WHERE url=%s AND duplicate_of IS NULL LIMIT 1',(row['payload'].get('url'),)).fetchone())
        reason=admission(row,policy_snapshot(c))
        if reason:return None,reason
        if row['status']=='running':
            if not row.get('lease_until') or row['lease_until']>=datetime.now(timezone.utc):return None,'ACTIVE_LEASE'
        elif row['status'] not in ('queued','retry_wait'):return None,'TASK_NOT_READY'
        # Claim only this manifest job; no global recovery, unpause or scheduler.
        claimed=c.execute("""UPDATE jobs SET status='running',attempts=attempts+1,worker_token=%s,
             lease_until=now()+interval '5 minutes',updated_at=now() WHERE id=%s RETURNING *""",(worker.WORKER_TOKEN,job_id)).fetchone()
        return claimed,''


def transport_counts(observations):
    article=[o for o in observations if not str((o.get('evidence') or {}).get('failure_stage') or '').startswith('robots')]
    robots=[o for o in observations if o not in article]
    return {'http_responses_received':sum(o['http_status'] is not None for o in observations),
       'article_http_responses_received':sum(o['http_status'] is not None for o in article),
       'robots_http_responses_received':sum(o['http_status'] is not None for o in robots),
       'confirmed_article_requests':sum(o['actual_request_sent'] is True for o in article),
       'unknown_article_request_outcomes':sum(o['actual_request_sent'] is None for o in article),
       'robots_checks_without_response':sum(o['http_status'] is None for o in robots)}


def immutable_before(article_id,started_at):
    if not article_id:return None
    with read() as c:
        v=c.execute('SELECT article_id,version,content_hash,document FROM article_versions WHERE article_id=%s AND created_at<=%s ORDER BY version DESC LIMIT 1',(article_id,started_at)).fetchone()
    return {**v['document'],'id':v['article_id'],'version':v['version'],'content_hash':v['content_hash'],'document':v['document']} if v else None


def _receipt(item,baseline):
    after_job=db.one('SELECT status,attempts,network_attempts,result,error FROM jobs WHERE id=%s',(item['job_id'],))
    result=after_job['result'] or {}
    observations=db.rows("""SELECT id,article_id,http_status,response_type,actual_request_sent,evidence FROM article_acquisition_observations
       WHERE job_id=%s AND observed_at>=%s ORDER BY observed_at,id""",(item['job_id'],baseline['started_at']))
    resolved_id=next((o['article_id'] for o in reversed(observations) if o.get('article_id')),None)
    basis='current_attempt_observation'
    if not resolved_id and after_job['status'] in ('completed','partial'):
        resolved_id=result.get('article_id');basis='successful_job_result'
    after=db.one('SELECT * FROM articles WHERE id=%s',(resolved_id,)) if resolved_id else current_article(item['url'])
    if not resolved_id:basis='input_url_no_new_acquisition_result'
    before=immutable_before(after['id'],baseline['started_at']) if after else None
    new_raw=bool(after and before is None and (resolved_id is not None))
    strict_after=strict_complete(after);strict_before=strict_complete(before)
    return {'job_id':item['job_id'],'observed_at':stamp(),'status':after_job['status'],'attempts':after_job['attempts'],
       'budgeted_logical_requests':max(0,after_job['network_attempts']-baseline['network_attempts']),
       **transport_counts(observations),'observation_ids':[o['id'] for o in observations],
       'http_statuses':[o['http_status'] for o in observations if o['http_status'] is not None],
       'existing_complete_body_reused':bool(after_job['status']=='completed' and result.get('existing_article_reused')),
       'new_raw_article':new_raw,'new_article':new_raw,'new_confirmed_article':bool(new_raw and strict_after),
       'new_stored_complete_body':bool(stored_complete(after) and not stored_complete(before)),
       'new_eligible_complete_body':bool(strict_after and not strict_before),
       'input_url':item['url'],'reported_final_url':result.get('source_url'),'resolved_article_url':after['url'] if after else None,
       'resolved_article_basis':basis,'input_article_id':baseline['article_id'],
       'resolved_before_version':before['version'] if before else None,'resolved_before_hash':before['content_hash'] if before else None,
       'resolved_before_stored_complete':stored_complete(before),'resolved_before_strict_complete':strict_before,
       'article_id':after['id'] if after else None,'article_version':after['version'] if after else None,'content_hash':after['content_hash'] if after else None,
       'error':channels.sanitize(after_job['error'])[:600],
       'measurement_scope':'resolved real acquisition article identity + immutable before version; robots separated; raw HTTP redirect hops not counted'}


def follow_up_manifest(path,*,max_seconds=60,max_jobs=12):
    """Only exact bodies from this executed batch; never global index claiming."""
    import wi_worker as worker
    from wi_article_quality import assess_article
    path=Path(path);m=json.loads(path.read_text(encoding='utf-8'))
    if m.get('schema_version')!=VERSION or m.get('database_schema')!=db.SCHEMA or m.get('mode')=='EXECUTING':
        raise ValueError('Follow-up requires a completed/checkpointed compatible batch')
    deadline=time.monotonic()+max_seconds;records=m.setdefault('local_followups',[])
    terminal={'completed','ALREADY_INDEXED','SOURCE_CHANGED','NOT_COMPLETE_BODY'}
    done={(r['article_id'],r['version']) for r in records if r['status'] in terminal}
    candidates={}
    for r in m.get('receipts',[]):
        if not r.get('article_id') or not r.get('article_version') or not r.get('new_stored_complete_body'):continue
        candidates[(r['article_id'],r['article_version'])]=r
    attempted=0
    for key,r in candidates.items():
        if key in done:continue
        if attempted>=max_jobs or time.monotonic()>=deadline:break
        a=db.one('SELECT * FROM articles WHERE id=%s',(key[0],))
        record={'article_id':key[0],'version':key[1],'observed_at':stamp(),'network_requests':0}
        if not a or a['version']!=key[1] or a['content_hash']!=r.get('content_hash'):
            record['status']='SOURCE_CHANGED';records.append(record);done.add(key);_dump(path,m);continue
        if not assess_article(a)['text_complete'] or effective_eligibility(a)['article_eligible'] is False:
            record['status']='NOT_COMPLETE_BODY';records.append(record);done.add(key);_dump(path,m);continue
        with db.connection() as c:
            c.execute("SET LOCAL statement_timeout='10s'");c.execute("SET LOCAL lock_timeout='2s'")
            job=c.execute("""UPDATE jobs SET status='running',attempts=attempts+1,worker_token=%s,
                 lease_until=now()+interval '5 minutes',updated_at=now()
               WHERE id=(SELECT id FROM jobs WHERE kind='research_index' AND payload->>'article_id'=%s
                 AND payload->>'version'=%s AND payload->>'channel_id'='local_processing'
                 AND status IN ('queued','retry_wait') AND NOT paused AND attempts<max_attempts AND available_at<=now()
                 ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *""",
                 (worker.WORKER_TOKEN,key[0],str(key[1]))).fetchone()
            indexed=None if job else c.execute("""SELECT d.id FROM research_documents d JOIN reference_term_index t ON t.document_id=d.id AND t.source_hash=d.source_hash
                 WHERE d.source_article_id=%s AND d.source_version=%s AND d.body_complete AND NOT d.metadata_only LIMIT 1""",key).fetchone()
        if not job:
            record['status']='ALREADY_INDEXED' if indexed else 'NO_READY_LOCAL_INDEX_JOB'
            if indexed:record['document_id']=indexed['id'];done.add(key)
            records.append(record);_dump(path,m);continue
        attempted+=1;worker.run_job(job)
        after=db.one('SELECT id,status,result,error,network_attempts FROM jobs WHERE id=%s',(job['id'],))
        if after['network_attempts']!=job['network_attempts']:raise RuntimeError('Local index unexpectedly used network')
        record.update(status=after['status'],job_id=after['id'],result=after['result'],error=after['error'])
        records.append(record)
        if after['status']=='completed':done.add(key)
        _dump(path,m)
    m['local_followups_pending']=len(set(candidates)-done)
    m['local_followup_last_checked_at']=stamp();_dump(path,m)
    return {'manifest':str(path),'attempted_local_jobs':attempted,'pending':m['local_followups_pending'],'records':records,'network_requests':0}


def resume_recent_followups(max_seconds=60):
    """Drain only body-linked pending checkpoints, bounded by time and file count."""
    deadline=time.monotonic()+max_seconds;paths=[];results=[]
    folder=db.ROOT/'runtime/body-batches'
    for day in (datetime.now(channels.BJ).date(),datetime.now(channels.BJ).date()-timedelta(days=1)):
        daily=folder/day.strftime('%Y%m%d')
        if daily.exists():paths.extend(sorted(daily.glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True)[:16])
    for path in paths[:16]:
        if time.monotonic()>=deadline:break
        if path.stat().st_size>2_000_000:continue
        m=json.loads(path.read_text(encoding='utf-8'))
        if m.get('schema_version')!=VERSION or m.get('mode') not in ('BATCH_FINISHED','TIME_BOUNDED_CHECKPOINT'):continue
        if m.get('local_followups_pending')==0:continue
        results.append(follow_up_manifest(path,max_seconds=max(1,deadline-time.monotonic()),max_jobs=12))
    return results


def execute(path,*,max_seconds=900,min_host_seconds=60):
    import wi_worker as worker
    path=Path(path).resolve();manifest=json.loads(path.read_text(encoding='utf-8'))
    if manifest.get('schema_version')!=VERSION or manifest.get('database_schema')!=db.SCHEMA:raise ValueError('Manifest schema mismatch')
    if not 30<=max_seconds<=3600 or not 5<=min_host_seconds<=600:raise ValueError('Bounds: seconds 30..3600, host interval 5..600')
    if len(manifest['jobs'])>50:raise ValueError('Oversized batch')
    deadline=time.monotonic()+max_seconds;completed={r['job_id'] for r in manifest['receipts']}
    # One small runner per database. Session advisory lock releases on crash.
    with db.connection() as lock:
        lock.autocommit=True
        if not lock.execute('SELECT pg_try_advisory_lock(hashtext(%s)) ok',('bounded-body:'+db.SCHEMA,)).fetchone()['ok']:
            return {'status':'ANOTHER_BATCH_RUNNING','batch_id':manifest['batch_id']}
        manifest['mode']='EXECUTING';manifest.setdefault('first_started_at',stamp());manifest.setdefault('baselines',{})
        legacy_plan={k:manifest.pop(k) for k in ('network_requests','business_rows_written') if k in manifest}
        if legacy_plan:manifest.setdefault('plan_only_metrics',legacy_plan)
        manifest['monetary_cost']=None;manifest['monetary_cost_status']='UNKNOWN_NO_COST_RECEIPT';_dump(path,manifest)
        for item in manifest['jobs']:
            if item['job_id'] in completed:continue
            if time.monotonic()>=deadline:break
            row=db.one('SELECT status,payload,network_attempts FROM jobs WHERE id=%s',(item['job_id'],))
            if not row or canonical_url(row['payload'].get('url',''))!=item['url']:raise ValueError('Manifest URL no longer matches job')
            baseline=manifest['baselines'].get(item['job_id'])
            if baseline and row['status'] in ('completed','partial','failed','auth_required','quota_exhausted','rate_limited','blocked'):
                # Crash after DB completion but before checkpoint: recover real observations.
                manifest['receipts'].append(_receipt(item,baseline));manifest.pop('current_job_id',None);_dump(path,manifest);continue
            latest=db.one("SELECT max(updated_at) moment FROM jobs WHERE channel_scope=%s AND network_attempts>0",(item['host'],))
            wait=max(0,min_host_seconds-(datetime.now(timezone.utc)-latest['moment']).total_seconds()) if latest and latest['moment'] else 0
            if time.monotonic()+wait>=deadline:break
            while wait>0:
                delay=min(1,wait);time.sleep(delay);wait-=delay
            from wi_acquisition_lock import public_body_lock,AcquisitionBusy
            try:
                with public_body_lock(item['url']):
                    before=current_article(item['url'])
                    if stored_complete(before) and not reusable_receipt({'payload':row['payload']}):
                        manifest['receipts'].append({'job_id':item['job_id'],'status':'SKIPPED','reason':'EXISTING_BODY_NEEDS_ROLE_OR_PERMISSION_REVIEW','observed_at':stamp()});_dump(path,manifest);continue
                    job,skip=claim_one(item['job_id'])
                    if not job:
                        if skip in ('ACTIVE_LEASE','MISSING_OR_LOCKED'):break
                        manifest['receipts'].append({'job_id':item['job_id'],'status':'SKIPPED','reason':skip,'observed_at':stamp()});_dump(path,manifest);continue
                    if not baseline:
                        baseline={'started_at':stamp(),'network_attempts':job['network_attempts'],'article_id':before['id'] if before else None,'article_version':before['version'] if before else None,'content_hash':before['content_hash'] if before else None,'stored_complete':stored_complete(before),'strict_complete':strict_complete(before)}
                        manifest['baselines'][job['id']]=baseline
                    job['payload']={**job['payload'],'bounded_body_batch':manifest['batch_id']}
                    manifest['current_job_id']=job['id'];_dump(path,manifest)
                    worker.run_job(job)
                    manifest['receipts'].append(_receipt(item,baseline));manifest.pop('current_job_id',None);_dump(path,manifest)
            except AcquisitionBusy:
                manifest['receipts'].append({'job_id':item['job_id'],'status':'SKIPPED','reason':'LOCAL_URL_BUSY','observed_at':stamp(),'confirmed_article_requests':0});_dump(path,manifest)
        manifest['mode']='BATCH_FINISHED' if len(manifest['receipts'])==len(manifest['jobs']) else 'TIME_BOUNDED_CHECKPOINT'
        manifest['updated_at']=stamp();manifest['totals']={key:sum(int(r.get(key,0)) for r in manifest['receipts']) for key in
             ('budgeted_logical_requests','http_responses_received','article_http_responses_received','robots_http_responses_received','confirmed_article_requests','unknown_article_request_outcomes','robots_checks_without_response','existing_complete_body_reused','new_article','new_raw_article','new_confirmed_article','new_stored_complete_body','new_eligible_complete_body')}
        manifest['actual_receipts']={'counts':manifest['totals'],'job_statuses':dict(Counter(r['status'] for r in manifest['receipts'])),'monetary_cost':None,'raw_http_call_count':None,'business_rows_written':None}
        _dump(path,manifest)
        remaining=deadline-time.monotonic()
        if remaining>1:follow_up_manifest(path,max_seconds=remaining,max_jobs=12)
    return {'batch_id':manifest['batch_id'],'mode':manifest['mode'],'jobs_recorded':len(manifest['receipts']),'totals':manifest['totals'],'manifest':str(path)}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('mode',choices=['plan','run','once']);p.add_argument('--manifest');p.add_argument('--execute',action='store_true')
    p.add_argument('--limit',type=int,default=12);p.add_argument('--max-priority',choices=['P0','P1','P2'],default='P1')
    p.add_argument('--max-seconds',type=int,default=900);p.add_argument('--min-host-seconds',type=int,default=60);a=p.parse_args()
    if a.mode in ('run','once') and not a.execute:p.error('Execution requires --execute; plan is read-only')
    if a.mode=='run' and not a.manifest:p.error('run requires existing --manifest')
    cycle_started=time.monotonic()
    if a.mode=='once':resume_recent_followups(max_seconds=min(60,a.max_seconds/4))
    if a.mode in ('plan','once'):
        manifest=plan(a.limit,max_priority=a.max_priority)
        path=Path(a.manifest) if a.manifest else db.ROOT/'runtime'/'body-batches'/datetime.now(channels.BJ).strftime('%Y%m%d')/(manifest['batch_id']+'.json')
        if path.exists():raise ValueError('Refuse to overwrite existing batch; run it to resume')
        _dump(path,manifest)
        output={'manifest':str(path),'candidates':len(manifest['jobs']),'eligible_unique':manifest['eligible_unique'],'skipped':manifest['skipped'],'mode':'PLAN_ONLY'}
    else:path=Path(a.manifest)
    if a.mode in ('run','once'):output=execute(path,max_seconds=max(30,int(a.max_seconds-(time.monotonic()-cycle_started))),min_host_seconds=a.min_host_seconds)
    print(json.dumps(output,ensure_ascii=False,default=str))

if __name__=='__main__':main()
