"""Durable reference discovery; original jobs, channels and article store are reused."""
import hashlib,json
from datetime import datetime,timezone,date
import wi_db as db
from wi_reference_access import ReferenceError,consume_refresh_budget
from wi_channels import sanitize

PENDING=('queued','running','retry_wait','paused_budget','quota_exhausted','rate_limited','auth_required','needs_login','blocked')
def _json(v):return json.dumps(v,sort_keys=True,ensure_ascii=False,default=str,separators=(',',':'))
def _jb(v):return db.Jsonb(json.loads(_json(v)))
def _hash(v):return hashlib.sha256(_json(v).encode()).hexdigest()
def _parameters(p):
    q=str(p.get('query') or '').strip();limit=p.get('limit',20);topics=p.get('topics') or []
    if not q or len(q)>1200 or '\x00' in q:raise ReferenceError('INVALID_QUERY','研究问题须为1至1200字。',422)
    if type(limit) is not int or not 1<=limit<=20:raise ReferenceError('INVALID_LIMIT','刷新最多20条发现结果。',422)
    if not isinstance(topics,list) or len(topics)>30 or any(not isinstance(t,str) or len(t)>100 for t in topics):raise ReferenceError('INVALID_TOPICS','主题格式无效。',422)
    result={'query':q,'topics':topics,'limit':limit}
    for k in ('start_date','end_date'):
        if p.get(k):
            try:result[k]=date.fromisoformat(str(p[k])[:10]).isoformat()
            except ValueError:raise ReferenceError('INVALID_DATE','时间范围无效。',422) from None
    if result.get('start_date') and result.get('end_date') and result['start_date']>result['end_date']:raise ReferenceError('INVALID_DATE','开始日期晚于结束日期。',422)
    for k in ('source_tiers','source_accounts','article_types'):
        if k in p:result[k]=p[k]
    for k in ('identity_verified_only','require_original','min_evidence_level'):
        if k in p:result[k]=p[k]
    key=p.get('idempotency_key')
    if key is not None and (not isinstance(key,str) or not 1<=len(key)<=150):raise ReferenceError('INVALID_IDEMPOTENCY_KEY','幂等键格式无效。',422)
    return result,key

def create_refresh_job(client,request_id,params):
    normalized,explicit=_parameters(params);signature=_hash(normalized)
    key='reference-refresh:'+_hash([client['client_id'],explicit or [signature,datetime.now(timezone.utc).strftime('%Y%m%d%H')]])
    with db.connection() as c:
        c.execute("SET LOCAL lock_timeout='2s'");c.execute("SET LOCAL statement_timeout='12s'")
        c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('reference-client:'+client['client_id'],))
        old=c.execute('SELECT id,status,payload FROM jobs WHERE dedupe_key=%s',(key,)).fetchone()
        if old:
            if old['payload'].get('parameters_sha256')!=signature:raise ReferenceError('IDEMPOTENCY_CONFLICT','同一幂等键已经用于不同参数。',409)
            return {'job_id':old['id'],'status':old['status'],'reused':True,'result_pending':old['status'] not in ('completed','partial')}
        count=c.execute("SELECT count(*) n FROM reference_jobs r JOIN jobs j ON j.id=r.job_id WHERE r.client_id=%s AND j.kind='reference_refresh' AND j.status=ANY(%s)",(client['client_id'],list(PENDING))).fetchone()['n']
        if count>=3:raise ReferenceError('PENDING_LIMIT','已有3个未结束的刷新任务；请先查看既有任务。',429)
        consume_refresh_budget(client,conn=c)
        jid=db.uid();payload={**normalized,'client_id':client['client_id'],'request_id':request_id,'parameters_sha256':signature,'channel_id':'article_search','host':'weixin.sogou.com'}
        c.execute("INSERT INTO jobs(id,kind,payload,dedupe_key,max_attempts,channel_id,channel_scope) VALUES(%s,'reference_refresh',%s,%s,2,'article_search','weixin.sogou.com')",(jid,_jb(payload),key))
        c.execute('INSERT INTO reference_jobs(job_id,client_id,request_id,query,topics,checkpoint) VALUES(%s,%s,%s,%s,%s,%s)',(jid,client['client_id'],request_id,normalized['query'],_jb(normalized['topics']),_jb({'phase':'QUEUED','parameters_sha256':signature})))
    return {'job_id':jid,'status':'queued','reused':False,'new_articles':0,'new_complete_bodies':0,'result_pending':True,'note':'任务已持久化，尚未搜索；不代表新增文章。'}

def get_job(client,job_id):
    r=db.one('''SELECT j.id job_id,j.kind,j.status,j.attempts,j.max_attempts,j.network_attempts,j.error,j.result,
        j.blocked_state,j.blocked_condition,j.resume_after,j.paused,j.created_at,j.updated_at,r.checkpoint
        FROM reference_jobs r JOIN jobs j ON j.id=r.job_id WHERE r.job_id=%s AND r.client_id=%s''',(job_id,client['client_id']))
    if not r:raise ReferenceError('JOB_NOT_FOUND','任务不存在或不属于当前调用方。',404)
    r['checkpoint']={k:v for k,v in (r.get('checkpoint') or {}).items() if k not in ('search_response','read_response')}
    return sanitize(r)

def _checkpoint(jid,patch):return db.one('UPDATE reference_jobs SET checkpoint=checkpoint || %s WHERE job_id=%s RETURNING checkpoint',(_jb(patch),jid))
def _state(jid):
    r=db.one('SELECT * FROM reference_jobs WHERE job_id=%s',(jid,))
    if not r:raise ValueError('Reference job ownership record missing')
    return r,r.get('checkpoint') or {}
def _failure(jid,e):
    _checkpoint(jid,{'last_error_type':type(e).__name__,'last_error':sanitize(str(e))[:1200],'last_error_at':datetime.now(timezone.utc).isoformat(),'receipt':getattr(e,'receipt',{})})
    if type(e).__name__=='KitError':e.stop_requests=True

def prepare_local_resume(job):
    """Route only an already claimed job with a trustworthy saved response locally."""
    kinds={'reference_refresh':'search_response','reference_read':'read_response','reference_feed_sync':'sync_response'}
    if job.get('kind') not in kinds or job.get('status')!='running' or job.get('paused'):return job
    row=db.one('''SELECT r.client_id,r.checkpoint,j.status,j.paused FROM reference_jobs r
      JOIN jobs j ON j.id=r.job_id WHERE r.job_id=%s''',(job['id'],))
    if not row or row['status']!='running' or row['paused'] or row['client_id']!=job.get('payload',{}).get('client_id'):return job
    cp=row.get('checkpoint') or {};saved=cp.get(kinds[job['kind']])
    finished=cp.get('phase')=='FINISHED' and isinstance(cp.get('result'),dict)
    if not finished and not (isinstance(saved,dict) and saved.get('success') is True):return job
    return {**job,'channel_id':'local_processing','channel_scope':'','payload':{**job.get('payload',{}),'channel_id':'local_processing','host':'','local_only':True}}

def _authorize_external(owner):
    client=db.one('SELECT active,expires_at,scopes FROM reference_clients WHERE client_id=%s',(owner['client_id'],))
    expired=bool(client and client.get('expires_at') and client['expires_at']<=datetime.now(timezone.utc))
    if not client or not client.get('active') or expired or 'refresh' not in (client.get('scopes') or []):
        error=ReferenceError('REFRESH_AUTHORIZATION_REVOKED','调用方刷新授权已失效；停止新增外部请求，已取得的回执保留。',403)
        error.stop_requests=True
        raise error

def _queue_read(parent,url):
    with db.connection() as c:
        key='reference-read:'+_hash([parent['client_id'],url])
        r=c.execute("INSERT INTO jobs(id,kind,payload,dedupe_key,max_attempts,channel_id,channel_scope) VALUES(%s,'reference_read',%s,%s,2,'public_wechat','mp.weixin.qq.com') ON CONFLICT(dedupe_key) DO UPDATE SET dedupe_key=EXCLUDED.dedupe_key RETURNING id,status",(db.uid(),_jb({'url':url,'channel_id':'public_wechat','client_id':parent['client_id'],'parent_job_id':parent['job_id']}),key)).fetchone()
        c.execute('INSERT INTO reference_jobs(job_id,client_id,request_id,query,topics,checkpoint) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(job_id) DO NOTHING',(r['id'],parent['client_id'],parent.get('request_id'),parent['query'],_jb(parent['topics']),_jb({'phase':'QUEUED','url':url})))
        return r

def _stored_articles(urls):
    if not urls:return []
    from wi_acquisition import canonical_url
    canonical=list(dict.fromkeys(canonical_url(url) for url in urls))
    return db.rows('''SELECT a.id,a.url,a.integrity_status,a.analysis_allowed FROM articles a
      WHERE a.duplicate_of IS NULL AND (a.url=ANY(%s) OR EXISTS(
        SELECT 1 FROM article_aliases x WHERE x.article_id=a.id AND x.url=ANY(%s)))''',(canonical,canonical))

def run_refresh(job):
    from wi_wechat_agent_kit import search_wechat_articles,original_url_candidate
    from wi_article_search import create_campaign,ensure_shard,save_search_results
    owner,cp=_state(job['id']);p=job['payload'];query=p['query'][:500]
    if cp.get('phase')=='FINISHED':return cp['result']
    try:
        if not cp.get('campaign_id'):
            start=p.get('start_date','2025-01-01')+'T00:00:00+08:00'
            end=(p['end_date']+'T23:59:59.999+08:00') if p.get('end_date') else datetime.now(timezone.utc).isoformat()
            campaign=create_campaign(start,end,{'kind':'reference_refresh','reference_job_id':job['id'],'actual_query':query})
            shard=ensure_shard(campaign['id'],query,campaign['window_start'],campaign['window_end'],provider='wechat_agent_kit',query=query)
            _checkpoint(job['id'],{'campaign_id':campaign['id'],'shard_id':shard['id'],'actual_query':query,'phase':'SEARCH_PENDING'})
        else:shard=db.one('SELECT * FROM article_search_shards WHERE id=%s',(cp['shard_id'],))
        _,cp=_state(job['id']);response=cp.get('search_response')
        if response is None:
            _authorize_external(owner)
            response=search_wechat_articles(query,limit=p.get('limit',20),time_range={'start_date':p.get('start_date'),'end_date':p.get('end_date')},filters={'scope':'global'})
            response={k:response[k] for k in ('success','articles','receipt','coverage','network_requested') if k in response}
            _checkpoint(job['id'],{'phase':'SEARCH_RECORDED','search_response':response})
        rows=response['articles'][:p.get('limit',20)];urls=[original_url_candidate(r.get('original_url')) for r in rows];urls=[u for u in urls if u]
        _,cp=_state(job['id'])
        if 'existing_article_ids' not in cp:
            existing=_stored_articles(urls)
            cp['existing_article_ids']=[r['id'] for r in existing];_checkpoint(job['id'],{'existing_article_ids':cp['existing_article_ids']})
        prior=db.one('SELECT id,evidence_hash FROM article_search_observations WHERE job_id=%s ORDER BY observed_at DESC LIMIT 1',(job['id'],))
        if not cp.get('ingest_result'):
            adapted=[{**r,'snippet':r.get('summary') or '', 'original_wechat_url':r.get('original_url') or '','account_name_hint':r.get('publisher') or ''} for r in rows]
            proof={'actual_search':True,'method':'wechat_agent_kit_cli_json','receipt':response.get('receipt',{}),'raw_query_result':response,'network_requested':response.get('network_requested'),'history_complete':False}
            if prior:proof.update(actual_search=False,execution_reused=True,source_observation_id=prior['id'],source_observation_hash=prior['evidence_hash'],parser_revision='reference-refresh-resume-1',new_network_requests=0)
            saved=save_search_results(shard,adapted,provider='wechat_agent_kit',proof=proof,job_id=job['id'],response_type='CLI_JSON',enqueue_bodies=False)
            _checkpoint(job['id'],{'phase':'INGESTED','ingest_result':saved})
            observation_id=saved['search_observation_id']
        else:observation_id=cp['ingest_result']['search_observation_id']
        current=_stored_articles(urls)
        reads=[];reused=[]
        from wi_industry_store import enqueue_article
        for a in current:
            enqueue_article(a['id'])
            if a['analysis_allowed'] and a['integrity_status'] in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL'):reused.append(a['id'])
            elif len(reads)<2:reads.append(_queue_read(owner,a['url']))
        new_ids=[a['id'] for a in current if a['id'] not in cp['existing_article_ids']]
        result={'delivery_status':'PARTIAL','search_completed':True,'search_observation_id':observation_id,'actual_query':query,'query_truncated':query!=p['query'],'external_filter_scope':'global search; source identity and quality filters are applied by local retrieval','results_discovered':len(rows),'new_articles':len(new_ids),'new_article_ids':new_ids,'new_complete_bodies':0,'reused_complete_article_ids':reused,'read_jobs':reads,'unresolved_discovery_links':sum(not original_url_candidate(r.get('original_url')) for r in rows),'note':'尽力发现；索引与读取任务不等于完整正文或历史全量。'}
        _checkpoint(job['id'],{'phase':'FINISHED','result':result});return result
    except Exception as e:_failure(job['id'],e);raise

def run_read(job):
    from wi_wechat_agent_kit import read_wechat_article,original_url_candidate
    from wi_industry_store import enqueue_article
    owner,cp=_state(job['id']);url=original_url_candidate(job['payload'].get('url'))
    if not url:raise ValueError('Read job requires a direct WeChat original URL candidate')
    if cp.get('phase')=='FINISHED':return cp['result']
    cached=next((r for r in _stored_articles([url]) if r['analysis_allowed'] and r['integrity_status'] in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL')),None)
    if cached:
        result={'article_id':cached['id'],'delivery_status':'COMPLETED','cache_hit':True,'network_requests':0,'new_complete_bodies':0}
        _checkpoint(job['id'],{'phase':'FINISHED','result':result});return result
    try:
        response=cp.get('read_response')
        if response is None:
            _authorize_external(owner)
            response=read_wechat_article(url);response={k:response[k] for k in ('success','article','receipt') if k in response}
            _checkpoint(job['id'],{'phase':'BODY_RECORDED','read_response':response})
        a=response['article']
        from wi_acquisition import parse_document
        # Kit returns innerHTML of #js_content, not a complete HTTP document.
        # The wrapper is only a parsing aid, never evidence of page completeness.
        html=a.get('body_html') or ''
        content=('<div id="js_content">'+html+'</div>') if html else a.get('body_markdown') or ''
        document=parse_document(content,a['original_url'],source_kind='wechat',format='html' if html else 'markdown',title=a.get('title') or '')
        if document.get('integrity_status') in ('ACCESS_RESTRICTED','PAGE_DELETED','AUTH_REQUIRED'):
            raise ValueError('Tool body is an access restriction, not article text')
        if not document.get('paragraphs'):raise ValueError('Tool body has no readable paragraphs')
        document.update(title=a.get('title') or document.get('title'),publisher=a.get('publisher') or '',author=a.get('author'),published_at=a.get('published_at'),integrity_status='PARTIAL_CONTENT',analysis_allowed=False,acquisition_method=a['acquisition_method'])
        document['metadata']={**document.get('metadata',{}),'provider':'wechat_agent_kit','reference_body_read':True,'extraction_input':'upstream_inner_html' if html else 'upstream_markdown','synthetic_container_for_parsing_only':bool(html),'content_storage_allowed':True,'search_snippet_is_not_body':False,'reference_export_allowed':False,'body_complete':False,'tool_receipt':response.get('receipt'),'completeness_note':a['completeness_note']}
        document['integrity_checks']={**document.get('integrity_checks',{}),'scope':'partial_tool_response','full_body_independently_checked':False}
        saved=db.save_article(document,job['id']);index=enqueue_article(saved['id'])
        result={'delivery_status':'PARTIAL','article_id':saved['id'],'article_version':saved['version'],'integrity_status':saved['integrity_status'],'new_complete_bodies':0,'body_saved':True,'index_job_id':index['id'] if index else None,'note':'真实正文已保存；完整性未独立核对，保留PARTIAL_CONTENT。'}
        _checkpoint(job['id'],{'phase':'FINISHED','result':result});return result
    except Exception as e:_failure(job['id'],e);raise