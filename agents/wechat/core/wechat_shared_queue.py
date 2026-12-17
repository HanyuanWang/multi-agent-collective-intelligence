"""One durable scheduler, per-agent plans, shared acquisition and raw corpus."""
import threading,re,json,time,os
from datetime import datetime,timedelta,timezone
import wi_db as db
from psycopg.types.json import Jsonb
import wechat_collector_shared as core
from wechat_business_extract import analyze,persist
from wi_channels import sanitize

STOP=threading.Event();THREAD=None;YUANBAO_THREAD=None
WORKER_NAME='yanxu-wechat-shared-scheduler/'+os.environ.get('WECHAT_AGENT_ID','unknown')+'/'+str(os.getpid())

def runtime_status():
    """Report loaded Python code, not merely the files currently on disk."""
    import hashlib,marshal
    import wechat_weekly_schedule as weekly
    import wechat_financing_rules as rules
    import wechat_company_profile as profile
    import wechat_investment_evidence as evidence
    owners=db.rows("""SELECT DISTINCT a.application_name FROM pg_locks l JOIN pg_stat_activity a ON a.pid=l.pid
     WHERE l.locktype='advisory' AND l.granted AND a.application_name LIKE 'yanxu-wechat-shared-scheduler%%'""")
    fingerprint=lambda f:hashlib.sha256(marshal.dumps(f.__code__)).hexdigest()
    return {'agent_id':os.environ.get('WECHAT_AGENT_ID'),'pid':os.getpid(),
     'local_scheduler_alive':bool(THREAD and THREAD.is_alive() and not STOP.is_set()),
     'scheduler_owners':[r['application_name'] for r in owners],
     'owns_scheduler':any(r['application_name']==WORKER_NAME for r in owners),
     'loaded_versions':{'financing_rules':rules.VERSION,'company_profile':profile.VERSION,'classification':evidence.VERSION},
     'loaded_code':{'weekly_planner':fingerprint(weekly.plan_week),'weekly_window':fingerprint(weekly.incremental_window),
      'financing_parser':fingerprint(rules.normalize),'company_profile':fingerprint(profile.materialize_profile)}}
def update(pid,**changes):
    assert set(changes)<={'status','checkpoint','result','error'}
    db.one('UPDATE wechat_agent_business.collection_plans SET '+','.join(k+'=%s' for k in changes)+',updated_at=now() WHERE plan_id=%s RETURNING plan_id',
           tuple(Jsonb(v) if isinstance(v,dict) else v for v in changes.values())+(pid,))

def submit(agent,request):
    if agent not in ('investment','research'):raise ValueError('Unknown agent')
    p=dict(request);today=datetime.now(core.BJ).date().isoformat()
    if p.get('mode')=='today':p.update(start_date=today,end_date=today)
    for k in ('start_date','end_date'):datetime.strptime(p[k],'%Y-%m-%d')
    minimum='2025-01-01' if agent=='investment' else '2026-01-01'
    if not minimum<=p['start_date']<=p['end_date']<=today:raise ValueError('Date outside supported window')
    allowed=db.rows("""SELECT w.whitelist_id FROM wechat_agent_business.whitelist w JOIN alpha_whitelist_accounts a USING(whitelist_id)
        WHERE w.agent_id=%s AND w.enabled AND a.enabled AND a.identity_status='MATCHED' AND (w.agent_id!='investment' OR (  COALESCE(a.identity_evidence->>'investment_expansion_action','')!='SKIPPED_BY_USER_20261119'  AND (COALESCE(a.identity_evidence->'source_expansion_20261119'->>'status','MATCHED')='MATCHED'  OR a.identity_evidence ? 'user_alias_confirmation')))""",(agent,))
    allowed={r['whitelist_id'] for r in allowed}
    ids=list(dict.fromkeys(p.get('account_ids') or sorted(allowed)))
    if not ids or not set(ids)<=allowed:raise ValueError('Select enabled matched accounts for this agent')
    p['account_ids']=ids;p['max_calls']=min(100,max(1,int(p.get('max_calls',10))))
    p['keyword']=str(p.get('keyword','')).strip()[:100]
    p['match_scope']=p.get('match_scope','body')
    if p['match_scope'] not in ('title','body'):raise ValueError('Invalid match scope')
    # Daily epoch shared by both agents; reruns may deliberately renew only on a later day.
    p['epoch']=today
    p['call_attribution_version']=1
    with db.connection() as c:
        c.execute("SELECT pg_advisory_xact_lock(hashtext('wechat-split-submit'))")
        old=c.execute("SELECT plan_id FROM wechat_agent_business.collection_plans WHERE agent_id=%s AND request=%s AND status IN ('QUEUED','RUNNING')",(agent,Jsonb(p))).fetchone()
        if old:return old
        pid=db.uid();c.execute('INSERT INTO wechat_agent_business.collection_plans(plan_id,agent_id,request) VALUES(%s,%s,%s)',(pid,agent,Jsonb(p)))
    return {'plan_id':pid}

def execute(plan):
    pid=plan['plan_id'];p=plan['request'];cp=dict(plan['checkpoint']);result=dict(plan['result']);calls=0
    for key in ('returned','saved','updated','existing','no_body','source_filtered','business_filtered','cache_pages','calls'):
        result.setdefault(key,0)
    while cp['account']<len(p['account_ids']) and not STOP.is_set():
        if not p.get('weekly_run_id') and p.get('mode')!='manual_weekly' and calls>=p['max_calls']:update(pid,status='BUDGET_PAUSED',checkpoint=cp,result=result);return
        ac=db.one("SELECT a.* FROM alpha_whitelist_accounts a JOIN wechat_agent_business.whitelist w USING(whitelist_id) WHERE w.agent_id=%s AND a.whitelist_id=%s AND w.enabled AND a.enabled AND a.identity_status='MATCHED' AND (w.agent_id!='investment' OR (  COALESCE(a.identity_evidence->>'investment_expansion_action','')!='SKIPPED_BY_USER_20261119'  AND (COALESCE(a.identity_evidence->'source_expansion_20261119'->>'status','MATCHED')='MATCHED'  OR a.identity_evidence ? 'user_alias_confirmation')))",(plan['agent_id'],p['account_ids'][cp['account']]))
        if not ac:raise RuntimeError('IDENTITY_PENDING: account disabled or changed')
        if p.get('mode')=='manual_weekly':
            from wechat_manual_body_batches import flush,sync_counts
            flush(plan,ac,STOP)
        budget_cache_only=False
        if p.get('mode')=='manual_weekly':
            used=db.one('SELECT count(*) n FROM alphapai_calls WHERE collection_plan_id=%s',(pid,))['n']
            budget_cache_only=not p.get('budget_unlimited',False) and used>=p['max_calls']
        elif p.get('weekly_run_id'):
            # Count recorded attempts, including failures, across resumes. Other
            # concurrent matching requests may conservatively consume this cap.
            used=db.one("SELECT count(*) n FROM alphapai_calls WHERE tool='search_wechat_articles' AND arguments->>'sourceName'=%s AND arguments->>'startDate'=%s AND arguments->>'endDate'=%s AND started_at>=%s",(ac['matched_name'],p['start_date'],p['end_date'],plan['created_at']))['n']
            budget_cache_only=used>=p['max_calls']
        try:
            key,text,cached=core.page(ac,p['start_date'],p['end_date'],cp['page'],p['epoch'],cache_only=p.get('cache_only',False) or budget_cache_only,plan_id=pid)
        except RuntimeError as exc:
            if p.get('mode')=='manual_weekly':
                from wechat_manual_body_batches import flush,sync_counts
                flush(plan,ac,STOP,force=True)
                sync_counts(pid,result)
            if budget_cache_only and 'CACHE_ONLY_PAUSED' in str(exc):
                update(pid,status='BUDGET_PAUSED',checkpoint=cp,result=result);return
            raise
        calls+=not cached;result['calls']+=not cached;result['cache_pages']+=cached
        items,counts=core.parse_page(text)
        if counts[1]!=cp['page'] or (not items and counts[0]>0):raise RuntimeError('PAGE_MISMATCH')
        # All directory metadata committed before the body batch starts.
        with db.connection() as c:
            c.execute('INSERT INTO wechat_agent_business.plan_requests(plan_id,request_key) VALUES(%s,%s) ON CONFLICT DO NOTHING',(pid,key))
            for item in items:
                c.execute('INSERT INTO wechat_agent_business.batch_items(plan_id,request_key,provider_article_id,metadata) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                    (pid,key,item['provider_article_id'],Jsonb({k:v for k,v in item.items() if k!='body'})))
        for offset,item in enumerate(items):
            if offset<cp.get('item',0):continue
            if STOP.is_set():update(pid,status='MANUAL_QUEUED' if p.get('mode')=='manual_weekly' else 'QUEUED',checkpoint=cp,result=result);return
            previous=db.one('SELECT status,article_id FROM wechat_agent_business.batch_items WHERE plan_id=%s AND request_key=%s AND provider_article_id=%s',(pid,key,item['provider_article_id']))
            if previous['status']!='DISCOVERED':cp['item']=offset+1;continue
            if p.get('mode')=='manual_weekly':
                from wechat_manual_weekly_policy import screen_article
                screening=screen_article(item,institution=ac.get('account_type')=='B')
                if not screening['candidate']:
                    cp['item']=offset+1;result['returned']+=1
                    result['metadata_filtered']=result.get('metadata_filtered',0)+1
                    with db.connection() as c:
                        c.execute("UPDATE wechat_agent_business.batch_items SET status='NOT_FINANCING_CANDIDATE',metadata=metadata || %s,updated_at=now() WHERE plan_id=%s AND request_key=%s AND provider_article_id=%s",(Jsonb({'screening':screening}),pid,key,item['provider_article_id']))
                        c.execute('UPDATE wechat_agent_business.collection_plans SET checkpoint=%s,result=%s,updated_at=now() WHERE plan_id=%s',(Jsonb(cp),Jsonb(result),pid))
                    continue
                result['candidate_articles']=result.get('candidate_articles',0)+1
                cp['item']=offset+1;result['returned']+=1
                with db.connection() as c:
                    c.execute("UPDATE wechat_agent_business.batch_items SET status='BODY_PENDING',metadata=metadata || %s,updated_at=now() WHERE plan_id=%s AND request_key=%s AND provider_article_id=%s",(Jsonb({'screening':screening}),pid,key,item['provider_article_id']))
                    c.execute('UPDATE wechat_agent_business.collection_plans SET checkpoint=%s,result=%s,updated_at=now() WHERE plan_id=%s',(Jsonb(cp),Jsonb(result),pid))
                continue
            saved=core.save_body(ac,item,p['start_date'],p['end_date'],str(core.CACHE/(key+'.json')))
            aid=saved.get('article_id');status=saved['status']
            if aid:
                result['existing' if status=='EXISTING' else 'updated' if status=='BODY_UPDATED' else 'saved']+=1
                # Business search uses alternatives instead of requiring every word in a compound title.
                hay=item['title'] if p['match_scope']=='title' else item['title']+'\n'+item['body']
                terms=[v.strip() for v in re.split(r'[,，;；]+',p['keyword']) if v.strip()]
                if terms and not any(v.casefold() in hay.casefold() for v in terms):
                    status='KEYWORD_NOT_MATCHED';result['business_filtered']+=1
            elif status in ('SOURCE_MISMATCH','OUT_OF_RANGE'):result['source_filtered']+=1
            else:result['no_body']+=1
            result['returned']+=1;cp['item']=offset+1
            with db.connection() as c:
                from wechat_corpus_membership import attach
                attach(c,aid,plan['agent_id'])
                c.execute('UPDATE wechat_agent_business.batch_items SET status=%s,article_id=%s,error=%s,updated_at=now() WHERE plan_id=%s AND request_key=%s AND provider_article_id=%s',(status,aid,saved.get('error'),pid,key,item['provider_article_id']))
                c.execute('UPDATE wechat_agent_business.collection_plans SET checkpoint=%s,result=%s,updated_at=now() WHERE plan_id=%s',(Jsonb(cp),Jsonb(result),pid))
        from wechat_business_jobs import enqueue_batch
        if p.get('mode')=='manual_weekly':
            from wechat_manual_body_batches import flush,sync_counts
            flush(plan,ac,STOP,force=not items or cp['page']>=counts[2])
            sync_counts(pid,result)
        else:enqueue_batch(pid,key)
        from wechat_business_jobs import process_one
        for _ in range(len(items)):
            if STOP.is_set():break
            process_one(manual=p.get('mode')=='manual_weekly')
        cp={'account':cp['account']+1,'page':1,'item':0} if not items or cp['page']>=counts[2] else {'account':cp['account'],'page':cp['page']+1,'item':0}
        update(pid,checkpoint=cp,result=result)
        STOP.wait(.5)
    update(pid,status='COMPLETED' if cp['account']>=len(p['account_ids']) else ('MANUAL_QUEUED' if p.get('mode')=='manual_weekly' else 'QUEUED'),checkpoint=cp,result=result)

def scheduler_once():
    with db.connection() as guard:
        if not guard.execute("SELECT pg_try_advisory_lock(hashtext('wechat-shared-scheduler')) ok").fetchone()['ok']:return
        guard.execute("SELECT set_config('application_name',%s,false)",(WORKER_NAME,))
        db.rows("UPDATE wechat_agent_business.collection_plans SET status='QUEUED' WHERE status='RUNNING' AND COALESCE(request->>'mode','')!='manual_weekly' RETURNING plan_id")
        last_weekly_tick=0.0
        while not STOP.wait(1):
            if time.monotonic()-last_weekly_tick>=60:
                from wechat_weekly_schedule import tick
                tick()
                last_weekly_tick=time.monotonic()
            from wechat_business_jobs import process_one
            process_one()
            plan=db.one("UPDATE wechat_agent_business.collection_plans SET status='RUNNING',attempts=attempts+1 WHERE plan_id=(SELECT plan_id FROM wechat_agent_business.collection_plans WHERE status='QUEUED' AND COALESCE(request->>'mode','')!='manual_weekly' AND attempts<4 ORDER BY created_at LIMIT 1) RETURNING *")
            if not plan:continue
            try:execute(plan)
            except Exception as exc:
                error=sanitize(str(exc))[:700];status='FAILED'
                for kind in ('BUDGET_PAUSED','AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED','CACHE_ONLY_PAUSED'):
                    if kind in error:status=kind;break
                update(plan['plan_id'],status=status,error=error)

def loop():
    while not STOP.is_set():
        try:scheduler_once()
        except Exception as exc:
            db.log('共享公众号调度器待恢复',level='error',details={'error':sanitize(str(exc))[:400]})
        STOP.wait(3)

def shared_alive():
    return db.one("""SELECT EXISTS(SELECT 1 FROM pg_locks l JOIN pg_stat_activity a ON a.pid=l.pid
     WHERE l.locktype='advisory' AND l.granted AND a.application_name LIKE 'yanxu-wechat-shared-scheduler%%') ok""")['ok']

def yuanbao_loop():
    while not STOP.wait(5):
        try:
            from wechat_yuanbao_worker import process_one
            process_one()
        except Exception as exc:
            db.log('元宝导入正文队列待恢复',level='error',details={'error':sanitize(str(exc))[:400]})

def start():
    global THREAD,YUANBAO_THREAD
    if os.environ.get('WECHAT_AGENT_ID')=='investment' and (not YUANBAO_THREAD or not YUANBAO_THREAD.is_alive()):
        STOP.clear();YUANBAO_THREAD=threading.Thread(target=yuanbao_loop,name='wechat-yuanbao-body',daemon=True);YUANBAO_THREAD.start()
    if THREAD and THREAD.is_alive():return
    STOP.clear();THREAD=threading.Thread(target=loop,name='wechat-shared-scheduler',daemon=True);THREAD.start()
