"""Bounded, opt-in provider adapters. No scheduler, login, proxy, or cookie sharing.

Qovia official raw:wechat API and Jason's LOCAL STORED feed export only.
Provider state/checkpoints live on D; PostgreSQL remains the article database.
Synthetic tests are separate from the real preflight report.
"""
from __future__ import annotations
import argparse,hashlib,json,os,re,time,uuid
from contextlib import contextmanager
from datetime import datetime,timezone,timedelta
from decimal import Decimal,InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit
import httpx
import wi_db as db
from wi_channels import retry_deadline
from wi_wechat_agent_kit import _check_host_holds,original_url_candidate

ROOT=Path(__file__).resolve().parent
STATE_ROOT=ROOT/'runtime/provider-trials'
VERSION='2026-11-12.1'
PRICES={'account_search':Decimal('0.005'),'articles':Decimal('0.005'),'article_content_v3':Decimal('0.01691')}

class TrialBlocked(RuntimeError):
    def __init__(self,state,reason,receipt=None):
        self.state=state;self.reason=reason;self.receipt=receipt or {}
        super().__init__(reason)


def _now():return datetime.now(timezone.utc).isoformat()
def _hash(value):return hashlib.sha256(value if isinstance(value,bytes) else json.dumps(value,sort_keys=True,default=str,ensure_ascii=False).encode()).hexdigest()
def _enabled(key):return os.getenv(key,'').strip().lower() in ('1','true','yes')
def _number(key):
    try:return max(0,int(os.getenv(key,'0')))
    except ValueError:return 0

def _amount(key):
    try:
        value=Decimal(os.getenv(key,'0'));return value if value.is_finite() and value>=0 else Decimal(0)
    except InvalidOperation:return Decimal(0)


def _json_write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    os.replace(tmp,path)


@contextmanager
def _provider_lock(provider):
    # Serialize admission AND response recording across processes. No new DB rows.
    with db.connection() as c:
        c.autocommit=True
        key='provider-trial:'+db.SCHEMA+':'+provider
        locked=c.execute('SELECT pg_try_advisory_lock(hashtextextended(%s,0)) ok',(key,)).fetchone()['ok']
        if not locked:raise TrialBlocked('LOCAL_BUSY','Another trial for this provider is running; no request admitted')
        try:yield
        finally:c.execute('SELECT pg_advisory_unlock(hashtextextended(%s,0))',(key,))


def configuration(provider):
    if provider=='qovia':
        key=os.getenv('QOVIA_KEY') or os.getenv('WI_QOVIA_API_KEY') or os.getenv('QOVIA_API_KEY','')
        return {'key':key,'base':'https://api.qovia.ai','authorized':_enabled('WI_QOVIA_AUTHORIZED'),
            'rights_basis':os.getenv('WI_QOVIA_RIGHTS_BASIS','').strip(),
            'scope_confirmed':'raw:wechat' in os.getenv('WI_QOVIA_SCOPES','').split(','),
            'daily_limit':_number('WI_QOVIA_DAILY_LIMIT'),'daily_usd':_amount('WI_QOVIA_DAILY_USD'),
            'storage_authorized':_enabled('WI_QOVIA_CONTENT_STORAGE_AUTHORIZED')}
    if provider=='jason_cache':
        return {'key':'','base':os.getenv('WI_WECHAT_DOWNLOAD_API_URL','').rstrip('/'),
            'authorized':_enabled('WI_JASON_CACHE_AUTHORIZED'),'rights_basis':os.getenv('WI_JASON_CACHE_RIGHTS_BASIS','').strip(),
            'scope_confirmed':True,'daily_limit':_number('WI_JASON_CACHE_DAILY_LIMIT'),'daily_usd':Decimal(0),
            'storage_authorized':_enabled('WI_JASON_CACHE_CONTENT_STORAGE_AUTHORIZED')}
    raise ValueError('Unsupported provider')


def preflight(provider,body=False):
    cfg=configuration(provider);reasons=[]
    if provider=='qovia' and not cfg['key']:reasons.append('API_KEY_MISSING')
    if not cfg['base']:reasons.append('SERVICE_URL_MISSING')
    if not cfg['authorized']:reasons.append('EXPLICIT_PROVIDER_AUTHORIZATION_MISSING')
    if not cfg['rights_basis']:reasons.append('RIGHTS_BASIS_MISSING')
    if not cfg['scope_confirmed']:reasons.append('RAW_WECHAT_SCOPE_NOT_CONFIRMED')
    if body and not cfg['storage_authorized']:reasons.append('BODY_STORAGE_PERMISSION_MISSING')
    if provider=='jason_cache' and cfg['base']:
        p=urlsplit(cfg['base'])
        if p.scheme!='http' or p.hostname not in ('127.0.0.1','localhost','::1') or p.username or p.password or p.query or p.fragment or p.path not in ('','/'):
            reasons.append('LOCAL_CACHE_BASE_URL_REQUIRED')
    if reasons:state='AUTH_REQUIRED'
    elif cfg['daily_limit']<=0 or (provider=='qovia' and cfg['daily_usd']<=0):
        state='QUOTA_EXHAUSTED';reasons.append('EXPLICIT_EXISTING_DAILY_BUDGET_REQUIRED')
    else:state='READY'
    return {'provider':provider,'adapter_version':VERSION,'state':state,'reasons':reasons,
        'credentials_present':bool(cfg['key']) if provider=='qovia' else None,
        'body_storage_authorized':cfg['storage_authorized'],'rights_basis_recorded':bool(cfg['rights_basis']),
        'daily_limit':cfg['daily_limit'],'daily_usd':str(cfg['daily_usd']),
        'quota_origin':'EXPLICIT_EXISTING_CONTRACT' if provider=='qovia' else 'EXPLICIT_LOCAL_CACHE_POLICY',
        'request_sent':False,'http_status':None,'state_path':str(STATE_ROOT/(provider+'.json'))}


def _load_state(provider):
    path=STATE_ROOT/(provider+'.json')
    state=json.loads(path.read_text('utf-8')) if path.exists() else {'state':'READY','attempts':0,'reserved_usd':'0','receipts':[]}
    day=datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    if state.get('day')!=day:
        state.update(day=day,attempts=0,reserved_usd='0')
        if state.get('state')=='QUOTA_EXHAUSTED' and state.get('reason')=='LOCAL_BUDGET':state.update(state='READY',reason='')
    return state


def _checkpoint(provider,checkpoint,state=None,reason=''):
    with _provider_lock(provider):
        current=_load_state(provider);current['checkpoint']={**checkpoint,'updated_at':_now()}
        if state:current.update(state=state,reason=reason)
        _json_write(STATE_ROOT/(provider+'.json'),current)


def _request(provider,path,params,operation,body=False):
    pf=preflight(provider,body)
    if pf['state']!='READY':raise TrialBlocked(pf['state'],','.join(pf['reasons']),pf)
    cfg=configuration(provider)
    if provider=='qovia' and path not in ('/v1/raw/wechat/account_search','/v1/raw/wechat/articles','/v1/raw/wechat/article_content_v3'):
        raise ValueError('Unsupported Qovia endpoint')
    if provider=='jason_cache' and path!='/api/feed/articles.json' and not re.fullmatch(r'/api/feed/article/[0-9]+[.]md',path):
        raise ValueError('Only local stored feed export is permitted')
    url=cfg['base']+path
    _check_host_holds(provider,url)
    with _provider_lock(provider):
        state=_load_state(provider)
        if state['state']=='RATE_LIMITED':
            retry=state.get('retry_at')
            if retry and datetime.fromisoformat(retry)<=datetime.now(timezone.utc):state['state']='READY'
        if state['state']!='READY':raise TrialBlocked(state['state'],state.get('reason','Persistent provider hold'),state.get('last_receipt'))
        price=PRICES[operation] if provider=='qovia' else Decimal(0)
        if state['attempts']>=cfg['daily_limit'] or (provider=='qovia' and Decimal(state['reserved_usd'])+price>cfg['daily_usd']):
            state.update(state='QUOTA_EXHAUSTED',reason='LOCAL_BUDGET');_json_write(STATE_ROOT/(provider+'.json'),state)
            raise TrialBlocked('QUOTA_EXHAUSTED','Explicit daily request/cost allowance exhausted')
        state['attempts']+=1;state['reserved_usd']=str(Decimal(state['reserved_usd'])+price)
        _json_write(STATE_ROOT/(provider+'.json'),state)
        receipt={'id':uuid.uuid4().hex,'provider':provider,'operation':operation,'started_at':_now(),
            'endpoint':url,'parameter_sha256':_hash(params),'request_sent':True,'http_status':None,
            'reserved_usd':str(price),'actual_charged_usd':None,'adapter_version':VERSION}
        data=b'';payload=None;error=None;began=time.monotonic()
        try:
            # No cookie jar, proxies, redirect forwarding, or browser fingerprints.
            headers={'Accept':'application/json' if not body or provider=='qovia' else 'text/markdown'}
            if cfg['key']:headers['Authorization']='Bearer '+cfg['key']
            with httpx.Client(timeout=30,follow_redirects=False,trust_env=False) as client:
                with client.stream('GET',url,params=params,headers=headers) as response:
                    receipt.update(http_status=response.status_code,response_type=response.headers.get('content-type',''),
                        retry_at=(retry_deadline(response.headers.get('retry-after')) or None))
                    if receipt['retry_at']:receipt['retry_at']=receipt['retry_at'].isoformat()
                    for chunk in response.iter_bytes():
                        data+=chunk
                        if len(data)>12_000_000:raise ValueError('RESPONSE_TOO_LARGE')
            receipt.update(response_sha256=_hash(data),response_bytes=len(data))
            if 'json' in receipt['response_type']:
                payload=json.loads(data)
                if not isinstance(payload,dict):raise ValueError('INVALID_ENVELOPE')
            code=((payload or {}).get('error') or {}).get('code') if isinstance((payload or {}).get('error'),dict) else (payload or {}).get('code')
            code=str(code or '')
            # Never store arbitrary error bodies or credentials from a provider.
            receipt['error_code']=code if re.fullmatch(r'[a-zA-Z0-9_-]{0,80}',code) else 'UNRECOGNIZED_ERROR'
            status=receipt['http_status']
            if status in (401,403):error=('AUTH_REQUIRED','PROVIDER_AUTHORIZATION')
            elif status==402 or code=='insufficient_balance':error=('QUOTA_EXHAUSTED','PROVIDER_BALANCE')
            elif status==429 or code=='upstream_busy':error=('RATE_LIMITED','SERVER_RETRY_CONDITION')
            elif status!=200:error=('DEGRADED','HTTP_'+str(status))
            elif provider=='qovia' and (payload is None or 'data' not in payload or 'meta' not in payload):raise ValueError('INVALID_ENVELOPE')
            if not error:
                if provider=='qovia':
                    charged=Decimal(str(payload['meta']['charged_usd']))
                    if not charged.is_finite() or charged<0:raise ValueError('INVALID_BILLING')
                    receipt['actual_charged_usd']=str(charged)
                    # Conservative allowance is never refunded automatically.
                if cfg['key']:data=data.replace(cfg['key'].encode(),b'[REDACTED]')
                body_path=STATE_ROOT/provider/(receipt['id']+'.response')
                body_path.parent.mkdir(parents=True,exist_ok=True);body_path.write_bytes(data)
                receipt.update(response_path=str(body_path),saved_response_sha256=_hash(data))
        except (httpx.HTTPError,ValueError,KeyError,InvalidOperation) as exc:
            error=('DEGRADED',type(exc).__name__)
            receipt['failure_type']=type(exc).__name__
        receipt['elapsed_seconds']=round(time.monotonic()-began,3);receipt['finished_at']=_now()
        if error:state.update(state=error[0],reason=error[1],retry_at=receipt.get('retry_at'))
        state['last_receipt']=receipt;state['receipts'].append(receipt['id'])
        _json_write(STATE_ROOT/provider/(receipt['id']+'.json'),receipt);_json_write(STATE_ROOT/(provider+'.json'),state)
        if error:raise TrialBlocked(*error,receipt)
        return payload if payload is not None else data.decode('utf-8'),receipt


def qovia_account_search(keyword):
    if not isinstance(keyword,str) or not 1<=len(keyword.strip())<=50:raise ValueError('keyword length 1..50 required')
    payload,receipt=_request('qovia','/v1/raw/wechat/account_search',{'keyword':keyword},'account_search')
    data=payload['data'] or {};items=data.get('items',[])
    if not isinstance(items,list):raise ValueError('Invalid account results')
    return {'accounts':items,'receipt':receipt,'account_identity_verified':False,'has_more':False}


def qovia_articles(mp_id,cursor=None):
    if not re.fullmatch(r'(gh|wxid)_[0-9a-zA-Z_]{1,59}',mp_id or ''):raise ValueError('mp_id must come from Qovia account_search, not MP_WXS ID')
    params={'mp_id':mp_id}
    if cursor:
        if not isinstance(cursor,str) or len(cursor)>1024:raise ValueError('Invalid cursor')
        params['cursor']=cursor
    payload,receipt=_request('qovia','/v1/raw/wechat/articles',params,'articles')
    data=payload['data'] or {};items=data.get('items',[]);more=data.get('has_more') is True;next_cursor=data.get('cursor')
    if not isinstance(items,list):raise ValueError('Invalid article list')
    if more and (not next_cursor or next_cursor==cursor):
        _checkpoint('qovia',{'mp_id':mp_id,'cursor':cursor,'receipt_id':receipt['id']},'PAGINATION_GAP','Missing/repeated Qovia cursor')
        raise TrialBlocked('PAGINATION_GAP','Missing/repeated Qovia cursor',receipt)
    entries=[]
    for item in items:
        link=original_url_candidate(item.get('url'))
        if not link:continue
        entries.append({'url':link,'title':item.get('title',''),'summary':item.get('digest',''),
            'published_at':item.get('published_at'),'author':item.get('author',''),'html':'','markdown':'',
            'content_available':False,'is_paid':item.get('is_paid') is True})
    _checkpoint('qovia',{'mp_id':mp_id,'cursor':next_cursor,'has_more':more,'receipt_id':receipt['id'],
        'unprocessed_urls':[e['url'] for e in entries]})
    return {'articles':entries,'next_cursor':next_cursor,'has_more':more,'directory_complete':False,
        'receipt':receipt,'observed_provider_mp_id':mp_id,'account_identity_verified':False}


def qovia_body(url):
    link=original_url_candidate(url)
    if not link:raise ValueError('A real WeChat article URL is required')
    # A new API must not be used to circumvent an existing source access hold.
    _check_host_holds('qovia',link)
    from wi_acquisition_lock import public_body_lock
    with public_body_lock(link):
        payload,receipt=_request('qovia','/v1/raw/wechat/article_content_v3',{'url':link},'article_content_v3',body=True)
    data=payload['data'] or {};html=data.get('content_multi_text') or data.get('content') or ''
    if not isinstance(html,str):raise ValueError('Invalid body type')
    return {'article':{'url':link,'title':data.get('title',''),'publisher':data.get('nick_name',''),
        'author':data.get('author',''),'html':html,'markdown':'','summary':data.get('desc',''),
        'published_at':None,'provider_unzoned_publish_time':data.get('pubtime') or data.get('create_time'),
        'body_complete':False,'integrity_status':'PARTIAL_CONTENT' if html.strip() else 'TITLE_ONLY'},
        'receipt':receipt,'body_observed':bool(html.strip()),'full_content_verified':False}


def jason_articles(fakeid,since=0,seen_ids=()):
    if not isinstance(fakeid,str) or not re.fullmatch(r'[A-Za-z0-9_=-]{1,100}',fakeid):raise ValueError('An explicitly mapped local fakeid is required')
    if type(since) is not int or since<0:raise ValueError('Invalid since cursor')
    payload,receipt=_request('jason_cache','/api/feed/articles.json',{'fakeid':fakeid,'since':since,'limit':200},'articles')
    items=payload.get('articles') if isinstance(payload,dict) else None
    if not isinstance(items,list):raise ValueError('Invalid local feed')
    if any(str(a.get('fakeid'))!=fakeid for a in items):raise ValueError('Local feed account mismatch')
    next_since=max([int(a.get('publish_time',0)) for a in items] or [since])
    # Overlap the final second on the next page; retain seen IDs. A full same-
    # second page cannot be safely paginated by this upstream protocol.
    next_cursor=max(since,next_since-1) if len(items)==200 else next_since
    stalled=len(items)==200 and next_cursor<=since
    unseen=[a for a in items if str(a.get('id')) not in {str(x) for x in seen_ids}]
    entries=[]
    for a in unseen:
        link=original_url_candidate(a.get('link'))
        if link:entries.append({'url':link,'title':a.get('title',''),'summary':a.get('digest',''),
            'publisher':a.get('nickname',''),'author':a.get('author',''),'published_at':a.get('publish_time'),
            'local_id':a.get('id'),'html':'','markdown':'','content_available':False})
    _checkpoint('jason_cache',{'fakeid':fakeid,'since':next_cursor,
        'seen_ids':list({str(x) for x in seen_ids}|{str(a.get('id')) for a in items}),
        'receipt_id':receipt['id'],'unprocessed_urls':[e['url'] for e in entries]},
        'PAGINATION_GAP' if stalled else None,'Upstream time-only cursor cannot cross this full page' if stalled else '')
    return {'articles':entries,'receipt':receipt,'next_since':next_cursor,
        'seen_ids':list({str(x) for x in seen_ids}|{str(a.get('id')) for a in items}),
        'state':'PAGINATION_GAP' if stalled else 'READY','has_more':len(items)==200 and not stalled,
        'directory_complete':False,'latest_20_verified':False,'ordering':'oldest_first_local_cache'}


def jason_body(article_id,source_url):
    if type(article_id) is not int or article_id<1:raise ValueError('Local numeric article ID required')
    # This endpoint reads existing SQLite only; it never polls or fetches upstream.
    expected=original_url_candidate(source_url)
    if not expected:raise ValueError('The listed source URL is required for cross-provider URL locking')
    from wi_acquisition_lock import public_body_lock
    with public_body_lock(expected):
        text,receipt=_request('jason_cache',f'/api/feed/article/{article_id}.md',{},'body',body=True)
    if not isinstance(text,str) or not text.startswith('---\n'):raise ValueError('Stored markdown frontmatter missing')
    parts=text.split('\n---\n',1)
    if len(parts)!=2:raise ValueError('Invalid frontmatter')
    fields={}
    for line in parts[0].splitlines()[1:]:
        key,sep,value=line.partition(':')
        if sep and key in ('title','author','nickname','fakeid','publish_time','source_url'):fields[key]=value.strip()
    link=original_url_candidate(fields.get('source_url'))
    if link!=expected:raise ValueError('Stored markdown URL does not match the listed article')
    return {'article':{'url':link,'title':fields.get('title',''),'publisher':fields.get('nickname',''),
        'author':fields.get('author',''),'published_at':fields.get('publish_time'),'markdown':parts[1],
        'html':'','body_complete':False,'integrity_status':'PARTIAL_CONTENT'},'receipt':receipt,
        'body_observed':bool(parts[1].strip()),'full_content_verified':False}


def ingest_page(account_id,result,provider):
    """Optional existing-pipeline bridge; never promotes provider content to L1."""
    from wi_fallback import _member,_save_entries
    import wi_scope as scope
    cfg=configuration(provider);receipt=result.get('receipt') or {}
    if receipt.get('provider')!=provider or receipt.get('http_status')!=200 or not receipt.get('response_path'):
        raise ValueError('Actual successful provider receipt required')
    raw=Path(receipt['response_path']).resolve()
    if not raw.is_relative_to((STATE_ROOT/provider).resolve()) or _hash(raw.read_bytes())!=receipt.get('saved_response_sha256'):
        raise ValueError('Provider response evidence mismatch')
    member=_member(account_id);entries=result.get('articles') or ([result['article']] if result.get('article') else [])
    # Do not infer identity from the query or a matching display name.
    batch=scope.record_batch(member['id'],provider,{'operation':receipt['operation']},
        {'articles':[{k:v for k,v in x.items() if k not in ('html','markdown')} for x in entries],
         'request_sent':True,'provider_receipt':receipt,'actual_search':False},
        cursor_out={'cursor':result.get('next_cursor'),'since':result.get('next_since')},
        status='PARTIAL',details={'directory_complete':False,'provider_receipt':receipt})
    return _save_entries(member,entries,provider,batch,cfg['storage_authorized'],cfg['rights_basis'])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('provider',choices=['qovia','jason_cache'])
    parser.add_argument('action',choices=['preflight','account-search','articles','body'])
    parser.add_argument('--source-url',help='Listed original URL for local body lock');parser.add_argument('--value');parser.add_argument('--cursor');parser.add_argument('--since',type=int,default=0)
    parser.add_argument('--import-account-id',help='Optional existing frozen member ID; does not assert article ownership')
    args=parser.parse_args()
    try:
        if args.action=='preflight':result=preflight(args.provider)
        elif args.action=='account-search' and args.provider=='qovia':result=qovia_account_search(args.value)
        elif args.action=='articles':result=qovia_articles(args.value,args.cursor) if args.provider=='qovia' else jason_articles(args.value,args.since)
        elif args.action=='body':result=qovia_body(args.value) if args.provider=='qovia' else jason_body(int(args.value),args.source_url)
        else:raise ValueError('Unsupported operation')
        if args.import_account_id:result['ingestion']=ingest_page(args.import_account_id,result,args.provider)
        # Large body is evidence on disk; stdout contains counts and receipt only.
        output={k:v for k,v in result.items() if k not in ('article','articles','accounts')}
        for key in ('articles','accounts'):
            if key in result:output[key+'_count']=len(result[key])
        print(json.dumps(output,ensure_ascii=False,default=str))
    except TrialBlocked as exc:
        print(json.dumps({'state':exc.state,'reason':exc.reason,'receipt':exc.receipt},ensure_ascii=False,default=str));return 2
    return 0

if __name__=='__main__':raise SystemExit(main())
