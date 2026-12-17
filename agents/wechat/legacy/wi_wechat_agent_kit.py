"""Pinned WeChat Agent Kit JSON adapter; PostgreSQL remains the source of record.

External calls use the existing channel budget and every recorded host hold.
No CAPTCHA retry, identity rotation, guessed feeds, or original/full-text claims.
"""
from __future__ import annotations
import hashlib,json,os,re,shutil,subprocess,tempfile,time,uuid
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit,parse_qs,urlencode,urlunsplit

ROOT=Path(__file__).resolve().parent
RUNTIME=ROOT/'runtime/wechat-agent-kit-0.2.1'
PACKAGE=RUNTIME/'node_modules/@qbu11/wechat-agent-kit'
CLI=PACKAGE/'dist/packages/cli/cli.js'
FETCH_GUARD=RUNTIME/'fetch-guard.mjs'
VERSION='0.2.1'
COMMIT='2f0f968936a75189229a6da19b5b1bc64a880435'
MAX_OUTPUT=12*1024*1024
PRIVATE=re.compile(r'token|cookie|password|secret|authorization|session|ticket|xsec|signature|api.?key|access.?key|^(?:key|auth|sig)$',re.I)

class KitError(RuntimeError):
    def __init__(self,code,message,receipt=None):
        self.code=code;self.receipt=receipt or {};self.retryable=False
        super().__init__(message)

def _safe_url(url):
    try:
        p=urlsplit(str(url or ''))
        if p.scheme not in ('https','http') or not p.hostname or p.username or p.password:return ''
        if p.port not in (None,443,80):return ''
        query={k:v for k,v in parse_qs(p.query,keep_blank_values=True).items() if not PRIVATE.search(k)}
        return urlunsplit((p.scheme,p.hostname,p.path,urlencode(query,doseq=True),''))
    except ValueError:return ''

def original_url_candidate(url):
    """Syntax check only. This function does not certify page access or identity."""
    safe=_safe_url(url)
    if not safe:return None
    p=urlsplit(safe)
    if p.scheme!='https' or p.hostname!='mp.weixin.qq.com':return None
    if re.fullmatch(r'/s/[A-Za-z0-9_-]{8,128}',p.path):return urlunsplit(('https',p.hostname,p.path,'',''))
    q=parse_qs(p.query)
    if p.path=='/s' and q.get('__biz') and re.fullmatch(r'\d+',q.get('mid',[''])[0]) and re.fullmatch(r'\d+',q.get('idx',[''])[0]):
        return urlunsplit(('https',p.hostname,p.path,urlencode({k:q[k][0] for k in ('__biz','mid','idx','sn') if k in q}),''))
    return None

def _clean(value):
    if isinstance(value,dict):return {k:_clean(v) for k,v in value.items() if not PRIVATE.search(str(k))}
    if isinstance(value,list):return [_clean(v) for v in value]
    if isinstance(value,str):
        if value.startswith(('http://','https://')):return _safe_url(value)
        return re.sub(r'(?i)(Bearer\s+)[^\s]+',r'\1[REDACTED]',value)
    return value

def _json_error(stderr):
    for line in reversed(stderr.splitlines()):
        try:
            obj=json.loads(line)
            if isinstance(obj,dict):return obj
        except ValueError:pass
    return {'success':False,'error':'CLI failed without a structured error','code':'CLI_PROCESS_ERROR'}

def runtime_info():
    manifest=RUNTIME/'installation.json'
    info=json.loads(manifest.read_text('utf-8')) if manifest.exists() else {}
    node=info.get('node_path') or shutil.which('node')
    installed=json.loads((PACKAGE/'package.json').read_text('utf-8')) if (PACKAGE/'package.json').exists() else {}
    pinned=bool(CLI.is_file() and info.get('cli_sha256')==hashlib.sha256(CLI.read_bytes()).hexdigest())
    guarded=bool(FETCH_GUARD.is_file() and info.get('fetch_guard_sha256')==hashlib.sha256(FETCH_GUARD.read_bytes()).hexdigest())
    return {'provider':'wechat_agent_kit','version':VERSION,'commit_sha':COMMIT,
            'installed':bool(pinned and guarded and node and Path(node).is_file() and installed.get('version')==VERSION),
            'node_path':node,'cli_path':str(CLI),'cache_directory':str(RUNTIME/'cache'),
            'main_database':'existing PostgreSQL','sqlite_role':'tool cache only','raw_cli_has_scheduler':False,
            'supports':['keyword-search','account-window','read','verified-feed-sync'],
            'transport_policy':'one admitted origin and one HTTP request; redirects rejected','account_history_coverage':'best_effort','original_url_requires_separate_access_evidence':True}

capabilities=runtime_info

def _execute(args,*,stdin=None,timeout=45,admitted_url=None):
    info=runtime_info()
    if not info['installed']:raise KitError('KIT_NOT_INSTALLED','Pinned WeChat Agent Kit runtime is unavailable')
    for child in ('tmp','cache','receipts'):(RUNTIME/child).mkdir(parents=True,exist_ok=True)
    env={k:v for k,v in os.environ.items() if k.upper() in ('PATH','SYSTEMROOT','WINDIR','COMSPEC','PATHEXT')}
    env.update(WECHAT_AGENT_DATA_DIR=str(RUNTIME/'cache'),TEMP=str(RUNTIME/'tmp'),TMP=str(RUNTIME/'tmp'),
               npm_config_cache=str(RUNTIME/'npm-cache'))
    guard_event=RUNTIME/'receipts'/('guard-'+uuid.uuid4().hex+'.json')
    origin=''
    if admitted_url:
        p=urlsplit(admitted_url)
        if p.scheme not in ('https','http') or not p.hostname or p.username or p.password:raise ValueError('Invalid admitted URL')
        origin=urlunsplit((p.scheme,p.netloc,'','',''))
    env.update(YANXU_KIT_ALLOWED_ORIGIN=origin,YANXU_KIT_GUARD_EVENT_PATH=str(guard_event))
    started=datetime.now(timezone.utc).isoformat();t=time.monotonic();receipt={'started_at':started,'command':args[0],'version':VERSION,'commit_sha':COMMIT,'shell':False,'network_policy':'single-request-no-redirect','admitted_host':urlsplit(admitted_url).hostname if admitted_url else None}
    with tempfile.TemporaryFile(dir=RUNTIME/'tmp') as out,tempfile.TemporaryFile(dir=RUNTIME/'tmp') as err:
        process=subprocess.Popen([info['node_path'],'--import',FETCH_GUARD.as_uri(),str(CLI),*args],cwd=ROOT,env=env,
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,stdout=out,stderr=err,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if stdin is not None:
            process.stdin.write(stdin.encode('utf-8'));process.stdin.close()
        failure=None
        while process.poll() is None:
            if time.monotonic()-t>timeout:failure='CLI_TIMEOUT';break
            if os.fstat(out.fileno()).st_size>MAX_OUTPUT or os.fstat(err.fileno()).st_size>65536:failure='CLI_OUTPUT_LIMIT';break
            time.sleep(.05)
        if failure:process.kill();process.wait(timeout=5)
        out.seek(0);err.seek(0);output=out.read(MAX_OUTPUT+1);errors=err.read(65537)
    receipt.update(elapsed_seconds=round(time.monotonic()-t,3),exit_code=process.returncode,
                   stdout_sha256=hashlib.sha256(output).hexdigest(),stderr_sha256=hashlib.sha256(errors).hexdigest())
    if len(output)>MAX_OUTPUT or len(errors)>65536:failure='CLI_OUTPUT_LIMIT'
    if failure:payload={'success':False,'code':failure,'error':'CLI execution limit reached; no automatic retry'}
    else:
        try:payload=json.loads(output.decode('utf-8')) if process.returncode==0 else _json_error(errors.decode('utf-8','replace'))
        except (ValueError,UnicodeError):payload={'success':False,'code':'INVALID_JSON','error':'CLI returned invalid JSON'}
    if not isinstance(payload,dict) or type(payload.get('success')) is not bool:payload={'success':False,'code':'INVALID_SCHEMA','error':'CLI result envelope is invalid'}
    if guard_event.exists():
        event=json.loads(guard_event.read_text('utf-8'))
        receipt['transport_guard']={**event,'evidence_path':str(guard_event)}
        # Upstream hybrid query may catch connector errors and return success.
        # Transport policy failures always remain visible structured failures.
        payload={'success':False,'code':event['code'],'error':event['message'],
                 'upstream_response':payload,'network_policy':'single-request-no-redirect'}
    payload=_clean(payload)
    target=RUNTIME/'receipts'/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
    with target.open('x',encoding='utf-8') as stream:json.dump({'receipt':receipt,'response':payload},stream,ensure_ascii=False,indent=2)
    receipt['evidence_path']=str(target)
    return payload,receipt

def _check_host_holds(channel,url):
    import wi_db as db
    import wi_channels as ch
    host=urlsplit(url).hostname or ''
    # A second adapter must never bypass an earlier hold for the same public host.
    holds=db.rows("SELECT * FROM channel_host_holds WHERE host=ANY(%s) AND state IN ('AUTH_REQUIRED','RATE_LIMITED','QUOTA_EXHAUSTED') ORDER BY updated_at DESC",([host,host.removeprefix('www.'),'www.'+host.removeprefix('www.')],))
    for hold in holds:
        blocked=ch._blocked(hold,channel,host)
        if blocked:raise blocked
    return host

def _consume_admitted_host(channel,url):
    import wi_channels as ch
    return ch.consume_request(channel,_check_host_holds(channel,url))

def _admit(channel,url):
    host=_check_host_holds(channel,url)
    from wi_acquisition import _check_robots,AccessRestricted,PUBLIC_ROBOTS_ROOT
    try:
        _check_robots(url,admission_check=lambda target:_consume_admitted_host(channel,target))
    except AccessRestricted as exc:
        p=urlsplit(url);origin=urlunsplit((p.scheme,p.netloc,'','',''))
        cache=PUBLIC_ROBOTS_ROOT/(hashlib.sha256(origin.encode()).hexdigest()+'.json')
        receipt={'provider':'wechat_agent_kit','stage':'robots_check','target_host':host,'target_path':p.path,
          'search_request_sent':False,'article_request_sent':False,'cli_started':False,'network_policy':'robots-first',
          'next_allowed_condition':'Source robots policy permits this path, or use another explicitly authorized source; no automatic retry'}
        if cache.is_file():
            try:
                raw=cache.read_bytes();policy=json.loads(raw)
                if policy.get('origin')==origin and policy.get('text_sha256')==hashlib.sha256(str(policy.get('text','')).encode()).hexdigest():
                    receipt.update(robots_policy_cache_path=str(cache),robots_policy_cache_sha256=hashlib.sha256(raw).hexdigest(),
                      robots_text_sha256=policy['text_sha256'],robots_http_status=policy.get('http_status'),robots_observed_at=policy.get('observed_at'))
            except (ValueError,OSError):pass
        code='ROBOTS_UNAVAILABLE' if getattr(exc,'stage','')=='robots_check' else 'ROBOTS_DISALLOWED'
        receipt['code']=code
        folder=RUNTIME/'receipts';folder.mkdir(parents=True,exist_ok=True)
        saved=folder/('robots-'+uuid.uuid4().hex+'.json')
        with saved.open('x',encoding='utf-8') as stream:json.dump(receipt,stream,ensure_ascii=False,indent=2)
        receipt['evidence_path']=str(saved)
        error=KitError(code,str(exc),receipt);error.stop_requests=True
        raise error from exc
    # Only charge the requested article/search once robots has actually allowed it.
    _consume_admitted_host(channel,url)

def _observe(payload,receipt,channel,url):
    import wi_channels as ch
    warnings=(payload.get('data') or {}).get('warnings',[]) if isinstance(payload.get('data'),dict) else []
    message=' '.join([str(payload.get('error','')),*map(str,warnings)])
    code=str(payload.get('code',''));host=urlsplit(url).hostname
    state=None
    if payload.get('needsUserAction') or code in ('CAPTCHA_REQUIRED','AUTH_REQUIRED') or re.search(r'captcha|verification|验证码|环境异常|登录|auth_required',message,re.I):state='AUTH_REQUIRED'
    elif code=='RATE_LIMITED' or re.search(r'HTTP 429|rate.limit|访问过于频繁',message,re.I):state='RATE_LIMITED'
    elif re.search(r'HTTP (401|403)',message):state='AUTH_REQUIRED'
    if state:
        condition='需完成来源官方验证或取得有效授权；本工具不会自动复验' if state=='AUTH_REQUIRED' else 'CLI未提供可信Retry-After；需确认允许重试的条件，禁止自动轮询'
        ch.set_state(channel,state,message[:1000],{'provider':'wechat_agent_kit','tool_code':code,'response_type':'CLI_JSON','receipt':receipt},host=host,next_allowed_condition=condition)
        error=ch.ChannelBlocked(channel,state,message[:1000],host=host,next_allowed_condition=condition)
        error.receipt=receipt
        raise error
    if not payload.get('success'):
        raise KitError(code or 'CLI_ERROR',message or 'CLI request failed',receipt)
    # Success is not proof of HTTP 200, identity, full text, or lifted previous holds.
    return payload

def _date(value):
    if value is None:return None
    from datetime import date
    text=str(value)
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}',text):date.fromisoformat(text);return text+'T00:00:00+08:00'
    parsed=datetime.fromisoformat(text.replace('Z','+00:00'))
    if parsed.tzinfo is None:raise ValueError('Date-time boundary requires timezone')
    return parsed.isoformat()

def _bounds(time_range):
    if not time_range:return []
    if isinstance(time_range,dict):start=time_range.get('start_date') or time_range.get('after');end=time_range.get('end_date') or time_range.get('before')
    else:start,end=time_range
    a=_date(start);b=_date(end)
    # Date-only end dates are inclusive in the user's Beijing calendar.
    if end and re.fullmatch(r'\d{4}-\d{2}-\d{2}',str(end)):b=str(end)+'T23:59:59.999+08:00'
    if a and b and datetime.fromisoformat(a)>datetime.fromisoformat(b):raise ValueError('start_date is later than end_date')
    return (['--after',a] if a else [])+(['--before',b] if b else [])

def _normalize_search(data):
    if not isinstance(data,dict) or not isinstance(data.get('articles'),list):raise KitError('INVALID_SCHEMA','query data.articles is not a list')
    rows=[];seen=set()
    for item in data['articles']:
        if not isinstance(item,dict) or not isinstance(item.get('title'),str):continue
        original=original_url_candidate(item.get('originalUrl'))
        discovery=_safe_url(item.get('discoveryUrl') or (None if original else item.get('url')))
        link=original or discovery
        if not link or link in seen:continue
        seen.add(link)
        rows.append({'upstream_id':item.get('id'),'title':item['title'],'publisher':item.get('account'),
            'author':None,'published_at':item.get('publishedAt'),'summary':item.get('summary'),
            'original_url':original,'original_url_status':'UNFETCHED_CANDIDATE' if original else 'NOT_RESOLVED',
            'discovery_url':discovery,'url':link,'source_url':link,'source_kind':'wechat',
            'metadata_only':True,'body_complete':False,'record_type':'ARTICLE_LEAD',
            'provider':'wechat_agent_kit','provenance':item.get('provenance',[])})
    return rows

def search_wechat_articles(query,limit=20,time_range=None,filters=None):
    filters=filters or {};scope=filters.get('scope','global')
    if scope not in ('local','global','hybrid'):raise ValueError('Invalid search scope')
    if not isinstance(query,str) or not query.strip() or query.lstrip().startswith('--') or len(query)>500:raise ValueError('query must be 1..500 characters')
    if type(limit) is not int or not 1<=limit<=100:raise ValueError('limit must be 1..100')
    args=['query','--keywords',query,'--scope',scope,'--limit',str(limit),*_bounds(time_range),'--json']
    account=filters.get('account')
    if account:
        if not isinstance(account,str) or account.lstrip().startswith('--') or len(account)>150:raise ValueError('Invalid account')
        args.extend(['--account',account])
    url='https://weixin.sogou.com/weixin'
    if scope!='local':_admit('article_search',url)
    payload,receipt=_execute(args,admitted_url=url if scope!='local' else None)
    if scope!='local':_observe(payload,receipt,'article_search',url)
    elif not payload.get('success'):raise KitError(payload.get('code','CLI_ERROR'),payload.get('error','Local CLI query failed'),receipt)
    rows=_normalize_search(payload.get('data'))
    return {'success':True,'articles':rows,'raw':payload,'receipt':receipt,
            'coverage':'tool-local-cache' if scope=='local' else 'best_effort_discovery',
            'network_requested':scope!='local','original_link_validation':'syntax_only_until_read'}

def search_account_articles(account,start_date,end_date,limit=20):
    # Empty keywords are valid in upstream account-window but not generic keyword API.
    if not isinstance(account,str) or not account.strip() or account.lstrip().startswith('--') or len(account)>150:raise ValueError('Invalid account')
    if type(limit) is not int or not 1<=limit<=100:raise ValueError('limit must be 1..100')
    args=['query','--account',account,'--scope','global','--limit',str(limit),*_bounds((start_date,end_date)),'--json']
    url='https://weixin.sogou.com/weixin';_admit('article_search',url)
    payload,receipt=_execute(args,admitted_url=url);_observe(payload,receipt,'article_search',url)
    return {'success':True,'articles':_normalize_search(payload.get('data')),'raw':payload,'receipt':receipt,'coverage':'best_effort_account_window','network_requested':True}

def read_wechat_article(original_url):
    url=original_url_candidate(original_url)
    if not url:raise ValueError('read requires a syntactically valid HTTPS mp.weixin.qq.com article link; discovery redirects are not accepted')
    _admit('public_wechat',url)
    payload,receipt=_execute(['read','--url',url,'--content','full','--json'],admitted_url=url);_observe(payload,receipt,'public_wechat',url)
    data=payload.get('data');article=data.get('article') if isinstance(data,dict) else None
    if not isinstance(article,dict):raise KitError('INVALID_SCHEMA','read returned no article',receipt)
    observed=original_url_candidate(article.get('canonicalUrl'))
    if not observed:raise KitError('INVALID_ORIGINAL_LINK','read did not resolve a WeChat original article',receipt)
    html=article.get('contentHtml') or '';markdown=article.get('contentMarkdown') or ''
    if not isinstance(html,str) or not isinstance(markdown,str) or not (html.strip() or markdown.strip()):raise KitError('BODY_MISSING','read returned no body content',receipt)
    metadata=article.get('metadata') if isinstance(article.get('metadata'),dict) else {}
    publisher=metadata.get('accountName')
    sources=data.get('sources',[])
    if not publisher and isinstance(sources,list):
        for source in sources:
            if isinstance(source,dict) and isinstance(source.get('metadata'),dict):
                publisher=source['metadata'].get('accountName')
                if publisher:break
    return {'success':True,'article':{'upstream_id':article.get('id'),'title':article.get('title'),
        'publisher':publisher,'author':article.get('author'),
        'published_at':article.get('publishedAt'),'original_url':observed,'source_url':observed,'source_kind':'wechat',
        'body_html':html,'body_markdown':markdown,'body_complete':False,
        'original_url_status':'READ_OBSERVED','integrity_status':'PARTIAL_CONTENT',
        'completeness_note':'Tool read succeeded; platform must independently assess body/media completeness',
        'acquisition_method':'wechat_agent_kit_0.2.1'},'raw':payload,'receipt':receipt}

def sync_authorized_feed(source_id,*,subscription_id=None,progress_callback=None):
    import wi_db as db
    source=db.one('SELECT id,name,kind,url,capabilities,store_content FROM sources WHERE id=%s',(source_id,))
    caps=(source or {}).get('capabilities') or {}
    if not source or source['kind'] not in ('rss','authorized_api') or not caps.get('feed_verified') or not caps.get('subscription_authorized'):
        raise KitError('FEED_AUTHORIZATION_REQUIRED','An existing verified feed with explicit subscription authorization is required')
    if not source.get('store_content') or caps.get('content_storage_authorized') is not True or not str(caps.get('content_storage_rights_basis') or '').strip():
        raise KitError('FEED_STORAGE_AUTHORIZATION_REQUIRED','Upstream sync persists feed bodies; explicit storage authorization and rights basis are required before any request')
    url=source['url']
    if subscription_id is not None and (not isinstance(subscription_id,str) or not re.fullmatch(r'[A-Za-z0-9:_-]{1,160}',subscription_id)):
        raise ValueError('Invalid persisted feed subscription ID')
    if subscription_id is None:
        _admit('authorized_rss',url)
        added,first=_execute(['subscribe','--feed-url-stdin','--json'],stdin=url,admitted_url=url);_observe(added,first,'authorized_rss',url)
        subscription_id=(added.get('data') or {}).get('id')
        if not isinstance(subscription_id,str):raise KitError('INVALID_SCHEMA','subscribe returned no subscription ID',first)
        if progress_callback:progress_callback({'subscription_id':subscription_id,'subscription_receipt':first,'phase':'SUBSCRIBED'})
    _admit('authorized_rss',url)
    result,receipt=_execute(['sync','--subscription-id',subscription_id,'--json'],admitted_url=url);_observe(result,receipt,'authorized_rss',url)
    runs=result.get('data')
    if not isinstance(runs,list) or len(runs)!=1 or not isinstance(runs[0],dict) or runs[0].get('subscriptionId')!=subscription_id or not runs[0].get('connectorId') or runs[0].get('status')!='succeeded':
        raise KitError('INVALID_SCHEMA','Targeted sync did not return a matching successful subscription run',receipt)
    return {'success':True,'source_id':source_id,'subscription_id':subscription_id,'connector_id':runs[0]['connectorId'],
            'sync_run_id':runs[0].get('id'),'cursor_before':runs[0].get('cursorBefore'),'cursor_after':runs[0].get('cursorAfter'),
            'raw':result,'receipt':receipt,'synced_to':'tool cache; main-database ingest still required','main_database_inserted':0}
