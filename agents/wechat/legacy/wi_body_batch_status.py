"""Bounded, cached, read-only operational measurements from receipts plus immutable DB versions."""
import json,threading,time
from collections import Counter,defaultdict
from datetime import datetime,timezone,timedelta
from pathlib import Path
from urllib.parse import urlsplit
import wi_db as db
from wi_article_quality import VERSION as QUALITY_VERSION,eligibility_policy_version
from wi_body_batch import VERSION,transport_counts
BJ=timezone(timedelta(hours=8));_LOCK=threading.Lock();_CACHE={}


def _json(path,max_bytes=2_000_000):
    if not path.is_file() or path.stat().st_size>max_bytes:return None
    return json.loads(path.read_text(encoding='utf-8-sig'))


def _manifests():
    folder=db.ROOT/'runtime/body-batches';paths=[]
    catalog=_json(folder/'registered-receipts.json',16000) or {}
    for raw in catalog.get('paths',[])[:16]:
        path=(db.ROOT/raw).resolve()
        if path.is_relative_to(db.ROOT.resolve()):paths.append(path)
    # Current/previous day plus bounded legacy flat receipts. No recursive archive scan.
    for day in (datetime.now(BJ).date(),datetime.now(BJ).date()-timedelta(days=1)):
        daily=folder/day.strftime('%Y%m%d')
        if daily.exists():paths.extend(sorted(daily.glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True)[:64])
    if folder.exists():paths.extend(sorted(folder.glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True)[:32])
    by_id={};bytes_read=0;errors=[]
    for path in dict.fromkeys(paths):
        if len(by_id)>=64 or bytes_read>=8_000_000:break
        try:
            if not path.exists():continue
            bytes_read+=path.stat().st_size;item=_json(path)
            if not isinstance(item,dict) or item.get('schema_version')!=VERSION or not item.get('first_started_at'):continue
            if item.get('database_schema')!=db.SCHEMA:continue
            previous=by_id.get(item['batch_id'])
            if not previous or len(item.get('receipts',[]))>len(previous.get('receipts',[])):
                item={**item,'receipt_file':str(path.relative_to(db.ROOT))};by_id[item['batch_id']]=item
        except (OSError,ValueError,KeyError):errors.append(path.name+': unreadable receipt')
    return list(by_id.values()),{'manifest_limit':64,'byte_limit':8_000_000,'bytes_read':bytes_read,'bounded_history':True,'errors':errors}


def _time(value):
    try:return datetime.fromisoformat(str(value).replace('Z','+00:00'))
    except (ValueError,TypeError):return None


def _version_state(row):
    if row is None:return None
    stored=row['analysis_allowed']=='true' and row['integrity_status'] in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL') and row['nonempty_body']
    strict=False if not stored else None if row['text_complete'] is None or row['article_eligible'] is None else bool(row['text_complete'] and row['article_eligible'])
    return {'stored':bool(stored),'strict':strict,'created_at':row['created_at']}


def _build():
    manifests,coverage=_manifests();day=datetime.now(BJ).date();entries=[];seen=set();versions=set()
    for m in manifests:
        jobs={j['job_id']:j for j in m.get('jobs',[])}
        for r in m.get('receipts',[])[:50]:
            base=(m.get('baselines') or {}).get(r.get('job_id')) or {};started=_time(base.get('started_at'))
            key=(r.get('job_id'),base.get('started_at'))
            if not started or key in seen:continue
            seen.add(key);item={'batch_id':m['batch_id'],'job':jobs.get(r['job_id'],{}),'receipt':r,'baseline':base,'started':started}
            entries.append(item)
            aid=r.get('article_id');av=r.get('article_version');bv=r.get('resolved_before_version')
            if aid and av:versions.add((aid,int(av)))
            if aid and bv:versions.add((aid,int(bv)))
    version_rows=[];observations=[];field_rows=[];queue=[];channels=[];holds=[]
    with db.connection() as c:
        c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        c.execute("SET LOCAL statement_timeout='5s'");c.execute("SET LOCAL lock_timeout='1s'");c.execute("SET LOCAL transaction_timeout='15s'")
        if versions:
            wanted=[{'article_id':a,'version':v} for a,v in versions]
            version_rows=c.execute("""WITH requested AS (SELECT * FROM jsonb_to_recordset(%s) AS t(article_id text,version integer))
             SELECT v.article_id,v.version,v.content_hash,v.created_at,v.document->>'analysis_allowed' analysis_allowed,
               v.document->>'integrity_status' integrity_status,length(btrim(COALESCE(v.document->>'markdown','')))>0 nonempty_body,
               q.text_complete,e.article_eligible,e.reviewed_at eligibility_reviewed_at FROM requested r JOIN article_versions v ON v.article_id=r.article_id AND v.version=r.version
             LEFT JOIN LATERAL (SELECT text_complete,document_hash FROM article_quality_assessments WHERE article_id=v.article_id AND article_version=v.version
               AND policy_version=%s ORDER BY assessed_at DESC LIMIT 1) q ON TRUE
             LEFT JOIN LATERAL (SELECT article_eligible,reviewed_at FROM article_eligibility_reviews WHERE article_id=v.article_id AND article_version=v.version
               AND document_hash=q.document_hash AND reviewer_version=%s ORDER BY reviewed_at DESC,id DESC LIMIT 1) e ON TRUE""",
             (db.Jsonb(wanted),QUALITY_VERSION,eligibility_policy_version())).fetchall()
        job_ids=list({e['receipt']['job_id'] for e in entries})
        if job_ids:
            observations=c.execute("SELECT id,job_id,http_status,actual_request_sent,evidence,observed_at FROM article_acquisition_observations WHERE job_id=ANY(%s) AND observed_at>=%s",(job_ids,datetime.combine(day,datetime.min.time(),BJ))).fetchall()
        field_rows=c.execute("""WITH latest AS (SELECT DISTINCT ON(review_key) r.* FROM reference_field_reviews r ORDER BY review_key,created_at DESC,id DESC)
          SELECT r.outcome,count(*) latest_current_fields,count(*) FILTER(WHERE r.created_at>=%s) today_fields FROM latest r JOIN articles a ON a.id=r.article_id AND a.version=r.article_version
          WHERE a.duplicate_of IS NULL GROUP BY r.outcome""",(datetime.combine(day,datetime.min.time(),BJ),)).fetchall()
        queue=c.execute("SELECT status,count(*) jobs FROM jobs WHERE kind='acquire' GROUP BY status ORDER BY status").fetchall()
        channels=c.execute("SELECT channel_id,state,retry_at FROM collection_channels WHERE channel_id IN ('weread','public_wechat','article_body','official_articles','authorized_api','authorized_rss') ORDER BY channel_id").fetchall()
        holds=c.execute("SELECT channel_id,host,state,retry_at,next_allowed_condition FROM channel_host_holds WHERE state IN ('AUTH_REQUIRED','RATE_LIMITED','QUOTA_EXHAUSTED') ORDER BY (host IN ('mp.weixin.qq.com','weread.qq.com')) DESC,updated_at DESC LIMIT 50").fetchall()
    values={(r['article_id'],r['version']):r for r in version_rows};new_raw=set();new_confirmed=set();stored_added=set();strict_added=set();unknown=[];host=defaultdict(lambda:Counter())
    last_run=None;last_success=None;last_review=None;today_jobs=set();status_counts=Counter();latest_job_attempts={};executed_attempts=0
    for entry in entries:
        r=entry['receipt'];start=entry['started'];last_run=max(last_run,start) if last_run else start
        if start.astimezone(BJ).date()!=day:continue
        job_id=r['job_id'];aid=r.get('article_id');after=values.get((aid,r.get('article_version')));before=values.get((aid,r.get('resolved_before_version')))
        today_jobs.add(job_id);status_counts[r['status']]+=1;executed_attempts+=1
        if job_id not in latest_job_attempts or start>latest_job_attempts[job_id][0]:latest_job_attempts[job_id]=(start,r['status'])
        hostname=urlsplit(entry['job'].get('url','')).hostname or 'unknown'
        if r.get('budgeted_logical_requests',0):host[hostname]['attempted_jobs']+=1
        if not after or after['content_hash']!=r.get('content_hash'):
            unknown.append({'job_id':job_id,'reason':'missing_or_changed_receipt_after_hash'});continue
        if r.get('resolved_before_version') and (not before or before['content_hash']!=r.get('resolved_before_hash')):
            unknown.append({'job_id':job_id,'reason':'missing_or_changed_receipt_before_hash'});continue
        if not before and after['created_at']<start:
            unknown.append({'job_id':job_id,'reason':'preexisting_result_identity_without_before_checkpoint'});continue
        after_state=_version_state(after);before_state=_version_state(before) if before else {'stored':False,'strict':False}
        if not before:new_raw.add(aid)
        if not before and after_state['strict'] is True:new_confirmed.add(aid)
        if after_state['stored'] and not before_state['stored']:stored_added.add(aid)
        if after_state['strict'] is True and before_state['strict'] is False:strict_added.add(aid)
        if after_state['strict'] is None or before_state['strict'] is None:unknown.append({'job_id':job_id,'reason':'body_role_or_permission_not_confirmed'})
        if after_state['strict'] is True:
            moment=after['created_at'];last_success=max(last_success,moment) if last_success else moment
            reviewed_at=after.get('eligibility_reviewed_at')
            if reviewed_at:last_review=max(last_review,reviewed_at) if last_review else reviewed_at
            if r.get('budgeted_logical_requests',0):host[hostname]['complete_body_jobs']+=1
    for counts in host.values():
        counts['complete_body_success_rate']=round(counts['complete_body_jobs']/counts['attempted_jobs'],4) if counts['attempted_jobs'] else None
    return {'observed_at':datetime.now(timezone.utc).isoformat(),'day_bj':day.isoformat(),'read_only':True,
       'last_execution_at':last_run.isoformat() if last_run else None,'last_eligible_body_success_at':last_success.isoformat() if last_success else None,
       'last_eligibility_reviewed_at':last_review.isoformat() if last_review else None,
       'success_time_basis':'article_versions.created_at; never receipt reconciliation time',
       'today':{'new_raw_article_records':len(new_raw),'new_confirmed_article_records':len(new_confirmed),'new_stored_complete_bodies':len(stored_added),
                'new_eligible_complete_bodies':len(strict_added),'executed_jobs':len(today_jobs),'executed_attempts':executed_attempts,
                'job_statuses':dict(Counter(value[1] for value in latest_job_attempts.values())),
                'attempt_statuses':dict(status_counts),'task_count_definition':'executed_jobs and job_statuses are unique job IDs (latest attempt); executed_attempts and attempt_statuses count distinct job/start checkpoints',
                'metric_unknown_jobs':unknown,
                'transport':transport_counts(observations)},'fields':field_rows,'field_scope':'latest field keys on current article versions; not whole-claim verification',
       'body_queue':queue,'channels':channels,'restricted_host_holds':holds,'host_hold_limit':50,
       'channel_availability_note':'Channel UNKNOWN/READY never overrides a host AUTH_REQUIRED or RATE_LIMITED hold.','host_success':dict(host),'host_success_definition':'strict complete body attempts / budgeted body attempts, including retries and transport failures; denominator counts attempts, not unique job IDs; no sources assumed accessible',
       'monetary_cost':None,'cost_status':'UNKNOWN_NO_MONETARY_COST_RECEIPT','coverage':coverage,
       'recent_batches':[{'batch_id':m['batch_id'],'mode':m['mode'],'receipt_file':m['receipt_file'],'first_started_at':m['first_started_at'],'recorded_jobs':len(m.get('receipts',[]))} for m in manifests],
       'growth_basis':'Unique resolved article IDs; exact before/after immutable version hashes plus text-completeness assessments and version-bound role reviews. Plan counts and replay totals excluded.'}


def status(force=False):
    with _LOCK:
        if not force and _CACHE and time.monotonic()-_CACHE['at']<15:return _CACHE['value']
        value=_build();_CACHE.update(at=time.monotonic(),value=value);return value
