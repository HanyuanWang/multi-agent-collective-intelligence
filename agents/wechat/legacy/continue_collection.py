"""Continue the user's real queue with a bounded, dated free local allowance."""
from __future__ import annotations
import argparse
import copy
import hashlib
import json
import sys
from datetime import datetime,timezone,timedelta
from pathlib import Path
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_channels as channels
from continue_channel_repair import write

BJ=timezone(timedelta(hours=8))


def configure(folder):
    before=json.loads((folder/'before.json').read_text('utf-8'))
    day=datetime.now(BJ).date().isoformat()
    path=ROOT/'delivery_config.json'
    config=json.loads(path.read_text('utf-8'))
    if config.get('paid_requests_authorized') is not False:
        raise RuntimeError('本次仅允许增加免费本地额度，不改变任何付费授权')
    policy=db.one("SELECT * FROM collection_channels WHERE channel_id='official_articles'")
    if policy['quota_origin']!='LOCAL_POLICY':raise RuntimeError('不是纯本地额度，禁止扩大')
    counter=db.one('SELECT * FROM channel_budget_counters WHERE channel_id=%s AND day_bj=%s',('official_articles',day))
    old=config.get('daily_channel_budgets',{}).get(day,{}).get('official_articles')
    if old is not None and old!=1000:raise RuntimeError('已存在其他当日预算，保留用户配置')
    config.setdefault('daily_channel_budgets',{}).setdefault(day,{})['official_articles']=1000
    evidence={'day_bj':day,'channel_id':'official_articles','old_daily_limit':policy['daily_limit'],
        'new_daily_limit':1000,'used_preserved':counter['used'],'extra_allowance_limit':400,
        'authorization':'用户要求继续收集剩余内容；三份原需求仅禁止扩大付费预算，未规定免费本地600上限',
        'expires_at':channels.reset_at().isoformat(),'baseline':str(folder/'before.json'),
        'paid_requests_authorized':False,'external_provider_quota_changed':False,'weread_hold_changed':False}
    write(folder/'local-allowance-plan.json',evidence)
    temporary=path.with_suffix('.continue.tmp')
    temporary.write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    temporary.replace(path)
    print(json.dumps({'configured_day':day,'today_official_limit':1000,'used_unchanged':counter['used'],
                      'tomorrow_base_limit':600,'paid_authorization_changed':False},ensure_ascii=False))


def inherit_known_restrictions(folder):
    rows=db.rows("""SELECT id,payload->>'url' AS url,error,updated_at FROM jobs
        WHERE kind='acquire' AND status='failed' AND error LIKE %s""",('%HTTP 403%',))
    inherited=[]
    for row in rows:
        host=urlsplit(row['url'] or '').hostname or ''
        if host not in ('www.morganstanley.com','morganstanley.com'):continue
        hold=db.one('SELECT * FROM channel_host_holds WHERE channel_id=%s AND host=%s',('official_articles',host))
        if hold and hold['state'] in ('READY','RATE_LIMITED'):continue
        meta=db.one("SELECT document->'metadata' AS metadata FROM articles WHERE url=%s",(row['url'],))
        evidence={'http_status':403,'response_type':(meta or {}).get('metadata',{}).get('content_type'),
                  'original_failed_job_id':row['id'],'observed_at':str(row['updated_at']),
                  'evidence_kind':'inherited_previous_actual_http_failure','new_request_sent':False}
        condition='此来源此前真实HTTP403；需要官方允许访问或合法授权后正常复验，不能因新任务重复请求'
        channels.set_state('official_articles','AUTH_REQUIRED',condition,evidence=evidence,
                           next_allowed_condition=condition,host=host)
        for job in db.rows("""SELECT id,payload FROM jobs WHERE kind='acquire'
            AND channel_id='official_articles' AND status='quota_exhausted' AND payload->>'url'=%s""",(row['url'],)):
            channels.mark_job_blocked(job['id'],channels.ChannelBlocked('official_articles','AUTH_REQUIRED',
                condition,next_allowed_condition=condition,host=host,admission_blocked=True))
            inherited.append({'id':job['id'],'host':host,'source_failed_job_id':row['id']})
    write(folder/'inherited-access-restrictions.json',inherited)
    return inherited


def local_work(folder):
    from wi_accel_reprocess import queue_reprocess_jobs,prepare_36kr_archive
    offline=queue_reprocess_jobs()
    prepared=prepare_36kr_archive()
    archive_job=None
    if prepared:
        document=prepared.get('document',prepared)
        digest=hashlib.sha256((document.get('url','')+'\n'+document.get('markdown','')).encode()).hexdigest()
        archive_job=db.enqueue('document',{'document':document,'channel_id':'local_processing',
            'local_archive_provenance':prepared.get('provenance',{})},'authorized-local-36kr:'+digest)
    result={'queued_at':datetime.now(BJ).isoformat(),'offline_reprocess':offline,
            'new_archive_job_id':archive_job['id'] if archive_job else None,'network_requests':0}
    write(folder/'local-dispatch.json',result)
    print(json.dumps({'offline_jobs':offline.get('queued',0),'archive_job_id':result['new_archive_job_id'],
                      'network_requests':0},ensure_ascii=False))
    return result


def activate(folder):
    plan=json.loads((folder/'local-allowance-plan.json').read_text('utf-8'))
    day=datetime.now(BJ).date().isoformat()
    if plan['day_bj']!=day:raise RuntimeError('临时本地额度已过期，按新日默认预算处理')
    inherited=inherit_known_restrictions(folder)
    channels.ensure_channels()
    with db.connection() as conn:
        policy=conn.execute("SELECT * FROM collection_channels WHERE channel_id='official_articles' FOR UPDATE").fetchone()
        counter=conn.execute('SELECT * FROM channel_budget_counters WHERE channel_id=%s AND day_bj=%s FOR UPDATE',('official_articles',day)).fetchone()
        if policy['daily_limit']!=1000 or policy['quota_origin']!='LOCAL_POLICY':
            raise RuntimeError('当前后台未加载当日纯本地额度配置')
        if policy['state']=='QUOTA_EXHAUSTED' and policy['evidence'].get('quota_origin')=='LOCAL_POLICY' and counter['used']<1000:
            channels._set(conn,'official_articles','UNKNOWN','本次继续指令增加今日免费本地可用资源；等待真实响应验证',
                {**plan,'quota_origin':'LOCAL_POLICY','used_preserved':counter['used']},None,
                '仅原合法官网任务可继续；域名授权和限流保持独立')
        elif policy['state'] not in ('READY','UNKNOWN','DEGRADED'):
            raise RuntimeError('当前存在非本地额度访问限制，不释放该暂停')
        key='local-allowance:'+day+':official_articles:'+folder.name
        conn.execute('INSERT INTO runtime_state(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING',(key,db.Jsonb(plan)))
    local=local_work(folder)
    resumed=channels.resume_eligible_jobs(1000)
    result={'activated_at':datetime.now(BJ).isoformat(),'inherited_restrictions':inherited,
            'offline_reprocess':local['offline_reprocess'],'new_archive_job_id':local['new_archive_job_id'],
            'resumed':resumed,'used_counter_not_reset':True,'weread_requests_sent':0}
    write(folder/'dispatch.json',result)
    print(json.dumps({'offline_reprocess_count':local['offline_reprocess'].get('queued',0),'new_archive_job_id':result['new_archive_job_id'],
                      'resumed_count':resumed['resumed'],'inherited_restrictions':len(inherited),
                      'used_counter_not_reset':True,'weread_requests_sent':0},ensure_ascii=False,default=str))


def verify(folder):
    from continue_channel_repair import observe
    before=json.loads((folder/'before.json').read_text('utf-8'))
    original=before['original_history_checkpoints']
    current=db.rows("SELECT id,payload FROM jobs WHERE id=ANY(%s)",(list(original),))
    unchanged=len(current)==len(original) and all(row['payload']==original[row['id']]['payload'] for row in current)
    pending_ids=[j['id'] for j in before['all_pending_jobs'] if j['kind']=='acquire' and j['channel_id']=='official_articles']
    jobs=db.rows('''SELECT id,kind,status,channel_id,blocked_state,blocked_condition,network_attempts,
        payload->>'directory_id' AS directory_id,result,error,updated_at FROM jobs
        WHERE id=ANY(%s) OR created_at>=%s ORDER BY created_at''',(pending_ids,before['observed_at']))
    receipts=[]
    for job in jobs:
        aid=job['result'].get('article_id')
        if not aid:continue
        article=db.one('SELECT * FROM articles WHERE id=%s',(aid,))
        if not article:continue
        doc=article['document']
        receipts.append({'job_id':job['id'],'kind':job['kind'],'article_id':aid,'title':article['title'],
            'source_kind':article['source_kind'],'article_version':article['version'],
            'integrity_status':article['integrity_status'],'analysis_allowed':article['analysis_allowed'],
            'characters':len(doc.get('markdown','')),'paragraphs':len(doc.get('paragraphs',[])),
            'url':article['url'],'acquisition_method':doc.get('acquisition_method') or doc.get('metadata',{}).get('provider'),
            'metadata':doc.get('metadata',{}),'published_at':article['published_at'],
            'first_collected_at':article['collected_at'],'last_checked_at':article['last_checked_at'],
            'network_attempts':job['network_attempts'],'transport_receipt':job['result'].get('transport_receipt'),
            'text_complete_receipt':job['result'].get('text_complete',False)})
        if article['analysis_allowed']:write(folder/('body-'+aid+'.json'),doc)
    state=observe()
    result={'observed_at':datetime.now(BJ).isoformat(),'state':state,'jobs':jobs,'body_receipts':receipts,
            'original_history_checkpoints':len(original),'history_payloads_unchanged':unchanged,
            'coverage':db.rows('SELECT status,count(*) AS n FROM history_coverage GROUP BY status'),
            'pending_original_job_ids':pending_ids,'history_complete':False,'independent_quality_verified':False}
    write(folder/'after.json',result)
    from collections import Counter
    since=datetime.fromisoformat(before['observed_at'])
    newids={r['article_id'] for r in receipts if r['analysis_allowed'] and r['text_complete_receipt']
            and r['first_collected_at']>=since}
    print(json.dumps({'observed_at':result['observed_at'],'history_checkpoints_unchanged':unchanged,
        'states':dict(Counter(j['kind']+':'+j['status'] for j in jobs)),
        'new_unique_text_articles':len(newids),
        'offline_reprocessed_article_ids':len({r['article_id'] for r in receipts if r['kind']=='document'
            and r['metadata'].get('offline_snapshot_reparse') and r['analysis_allowed']}),
        'channels':[{k:c.get(k) for k in ('channel_id','state','used_today','remaining')} for c in state['channels']]},ensure_ascii=False,default=str))


def review_media(folder):
    evidence=folder/'independent-media-review-20261103-163012.json'
    if not evidence.is_file():raise RuntimeError('需要已经保存的实际媒体结构复核证据')
    article=db.one('SELECT * FROM articles WHERE id=%s',('05bac0833fd542a09ed185bd35a369e0',))
    if not article or article['source_kind']!='official' or '来自月球' not in article['title']:
        raise RuntimeError('目标与已经复核的文章不一致，未变更数据')
    doc=copy.deepcopy(article['document'])
    if not (len(doc.get('assets',[]))>=7 and len(doc.get('markdown',''))==192):
        raise RuntimeError('正文已改变，需要重新复核媒体结构')
    if not article['analysis_allowed']:
        print(json.dumps({'already_partial':True,'network_requests':0}));return
    doc.update(integrity_status='PARTIAL_CONTENT',analysis_allowed=False)
    doc.setdefault('integrity_checks',{}).update(primary_content_requires_unread_media=True,
        complete_body_not_only_introduction=False)
    doc.setdefault('metadata',{})['body_completeness_review']={
        'method':'agent_structural_review_of_saved_text_and_media','evidence_path':str(evidence),
        'evidence_sha256':hashlib.sha256(evidence.read_bytes()).hexdigest(),
        'reason':'文字仅为开场与更新引言，主要内容为7张图片，6张长图无文字替代或OCR；不得将引言当作完整正文',
        'prior_version':article['version'],'reviewed_at':datetime.now(BJ).isoformat(),
        'original_version_preserved':True,'network_requests':0}
    revised=db.save_article(doc,validation_correction=True)
    from wi_processing import record_processing
    record_processing(revised)
    result={'article_id':article['id'],'prior_version':article['version'],'new_version':revised['version'],
            'integrity_status':revised['integrity_status'],'body_and_assets_preserved':True,'network_requests':0}
    write(folder/'media-integrity-correction.json',result)
    print(json.dumps(result,ensure_ascii=False))


def review_yue(folder):
    evidence=folder/'short-body-completeness-review.json'
    article=db.one('SELECT * FROM articles WHERE id=%s',('83176c532ed74d6581363edcf73eda9a',))
    if not evidence.is_file() or not article or article['source_kind']!='official' or 'YUE' not in article['title']:
        raise RuntimeError('缺少已经复核的同一篇画像长图文章及证据')
    doc=copy.deepcopy(article['document'])
    if len(doc.get('markdown',''))!=323 or len(doc.get('assets',[]))<5:
        raise RuntimeError('正文已改变，需要重新复核')
    if not article['analysis_allowed']:
        print(json.dumps({'already_partial':True,'network_requests':0}));return
    doc.update(integrity_status='PARTIAL_CONTENT',analysis_allowed=False)
    doc.setdefault('integrity_checks',{}).update(primary_content_requires_unread_media=True,
                                               complete_body_not_only_introduction=False)
    doc.setdefault('metadata',{})['body_completeness_review']={
        'method':'agent_structural_review_of_saved_text_and_media','evidence_path':str(evidence),
        'evidence_sha256':hashlib.sha256(evidence.read_bytes()).hexdigest(),
        'reason':'文字只含摘要统计及报名动员，画像主体在五张无文字替代的长图，未完成OCR核验',
        'prior_version':article['version'],'reviewed_at':datetime.now(BJ).isoformat(),
        'original_version_preserved':True,'network_requests':0}
    revised=db.save_article(doc,validation_correction=True)
    from wi_processing import record_processing
    record_processing(revised)
    result={'article_id':article['id'],'prior_version':article['version'],'new_version':revised['version'],
            'integrity_status':revised['integrity_status'],'body_and_assets_preserved':True,'network_requests':0}
    write(folder/'yue-media-integrity-correction.json',result)
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=['configure','activate','verify','local','review-media','review-yue'])
    parser.add_argument('--run-dir',type=Path,required=True)
    args=parser.parse_args();folder=args.run_dir.resolve()
    if not folder.is_relative_to((ROOT/'acceptance').resolve()) or not (folder/'before.json').is_file():
        raise ValueError('需要本轮独立保存的真实基线目录')
    {'configure':configure,'activate':activate,'verify':verify,'local':local_work,
     'review-media':review_media,'review-yue':review_yue}[args.mode](folder)
