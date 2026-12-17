"""Authorized provider contracts, independent channel evidence and safe pagination.

Neither an endpoint being configured nor a title/description being returned is
evidence of fulltext availability. Tokens stay on the configured origin.
"""
import json
import hashlib
import os
import re
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from typing import Protocol
from urllib.parse import urlsplit, urlencode
from xml.etree import ElementTree as ET
import httpx


class WeChatArticleProvider(Protocol):
    name: str
    def discover(self, query: str, account: str = '') -> list[dict]: ...


class ProviderFailure(RuntimeError):
    def __init__(self, channel, state, message, *, http_status=None, response_type='', retry_at=None):
        self.channel_id=channel
        self.channel_state=state
        self.business_state='PAUSED_BUDGET' if state=='QUOTA_EXHAUSTED' else 'BLOCKED'
        self.stop_requests=True
        self.http_status=http_status
        self.response_type=response_type
        self.retry_at=retry_at
        super().__init__(message)


def _channel_state(channel,state,reason,**kwargs):
    # Import lazily so parsers remain usable without a running database.
    from wi_channels import set_state
    return set_state(channel,state,reason,**kwargs)


def _request_budget(channel):
    from wi_channels import consume_request
    return consume_request(channel)


def _authorization_probe(channel,url,authorized,key):
    from wi_channels import authorization_probe
    revision=hashlib.sha256(json.dumps({'endpoint':url,'authorized':authorized,'token':key},sort_keys=True).encode()).hexdigest()
    return authorization_probe(channel,revision)


def _retry_at(value):
    if not value:return None
    try:
        if str(value).strip().isdigit():
            return (datetime.now(timezone.utc)+timedelta(seconds=int(value))).isoformat()
        try:return parsedate_to_datetime(str(value)).astimezone(timezone.utc).isoformat()
        except (ValueError,TypeError):
            stamp=datetime.fromisoformat(str(value).replace('Z','+00:00'))
            return stamp.isoformat() if stamp.tzinfo else None
    except (ValueError,TypeError,OverflowError):return None


def _failure(channel,state,reason,*,http_status=None,response_type='',retry_at=None,platform_code=None):
    condition=('本人完成合法授权或更新该服务有效凭据' if state=='AUTH_REQUIRED' else
               '供应商配额按合同重置，或用户提供已获授权的可用额度；不自动购买或扩大预算' if state=='QUOTA_EXHAUSTED' else
               ('到达 Retry-After 指定时间后有界重试；仍限流则继续退避' if retry_at else '服务未提供可核实的重试时间；保持暂停，核对服务允许条件后人工复验') if state=='RATE_LIMITED' else
               '修复提供方返回格式或接口后手动复验')
    _channel_state(channel,state,reason,evidence={'http_status':http_status,'response_type':response_type,
        'platform_code':platform_code,'request_sent':http_status is not None},retry_at=retry_at,
        next_allowed_condition=condition)
    raise ProviderFailure(channel,state,reason,http_status=http_status,response_type=response_type,retry_at=retry_at)


def configured_get(url, key='', channel='authorized_api', return_metadata=False):
    # Local bridge endpoint is administrator configured in .env, never user supplied.
    p = urlsplit(url)
    if p.username or p.password or p.scheme not in ('https','http') or not p.hostname:
        raise ValueError('非法适配服务地址')
    if p.scheme == 'http' and p.hostname not in ('127.0.0.1','localhost','::1'):
        raise ValueError('远程适配服务必须使用 HTTPS')
    _request_budget(channel)
    with httpx.Client(timeout=25,follow_redirects=False,trust_env=False) as client:
        with client.stream('GET',url,headers={'Authorization':'Bearer '+key} if key else {}) as res:
            content_type=res.headers.get('content-type','').split(';',1)[0].lower()
            if 300<=res.status_code<400:
                _failure(channel,'DEGRADED','配置的服务发生重定向；未转发任何凭据',http_status=res.status_code,response_type=content_type)
            if res.status_code in (401,403):
                _failure(channel,'AUTH_REQUIRED','授权服务拒绝访问，需要该通道的合法有效授权',http_status=res.status_code,response_type=content_type)
            if res.status_code==429:
                _failure(channel,'RATE_LIMITED','授权服务返回 HTTP 429，已停止本次请求',http_status=429,response_type=content_type,
                         retry_at=_retry_at(res.headers.get('retry-after')))
            if not 200<=res.status_code<300:
                _failure(channel,'DEGRADED','授权服务返回非成功 HTTP 状态',http_status=res.status_code,response_type=content_type)
            chunks=[]; total=0
            for chunk in res.iter_bytes():
                total += len(chunk)
                if total > 8_000_000: raise ValueError('适配服务响应超过 8MB')
                chunks.append(chunk)
            body=b''.join(chunks)
            if 'html' in content_type and re.search(rb'captcha|verify you are human|login required|access denied',body[:20000],re.I):
                _failure(channel,'AUTH_REQUIRED','授权服务返回登录或人工验证页面，未继续读取',http_status=res.status_code,response_type=content_type)
            return {'body':body,'http_status':res.status_code,'response_type':content_type} if return_metadata else body


def _date(value):
    if not value:return None
    try:
        if isinstance(value,(int,float)) or str(value).isdigit():
            number=float(value)
            if number>100_000_000_000:number/=1000
            return datetime.fromtimestamp(number,timezone.utc).isoformat()
        stamp=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    except ValueError:
        try:stamp=parsedate_to_datetime(str(value))
        except (ValueError,TypeError):return None
    return stamp.isoformat() if stamp.tzinfo else None


def _entry(item):
    if not isinstance(item,dict):raise ValueError('文章条目必须是对象')
    url=item.get('url') or item.get('source_url') or ''
    parsed=urlsplit(str(url))
    if parsed.scheme not in ('https','http') or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('文章条目需要不含凭据的 HTTP(S) 原始地址')
    # Descriptions and summaries are deliberately never promoted to body HTML.
    html=item.get('html') or item.get('content_html') or ''
    markdown=item.get('markdown') or ''
    return {'url':url,'title':str(item.get('title') or ''),'publisher':str(item.get('publisher') or item.get('account_name') or ''),
            'author':str(item.get('author') or ''),'published_at':_date(item.get('published_at') or item.get('publish_time') or item.get('pubDate')),
            'html':str(html),'markdown':str(markdown),'summary':str(item.get('summary') or item.get('description') or ''),
            'review_id':str(item.get('review_id') or ''),'content_available':bool(html or markdown),
            'account_stable_id':str(item.get('account_stable_id') or item.get('book_id') or ''),
            'provider_visible_at':_date(item.get('provider_visible_at'))}


def rss_entries(raw):
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise ValueError('不接受 XML 外部实体')
    tree=ET.fromstring(raw)
    rows=[]
    for item in tree.findall('.//item') + tree.findall('{http://www.w3.org/2005/Atom}entry'):
        atom='{http://www.w3.org/2005/Atom}'
        link=item.findtext('link')
        if not link:
            node=item.find(atom+'link'); link=node.get('href','') if node is not None else ''
        if urlsplit(link or '').scheme not in ('https','http'): continue
        body=item.findtext('{http://purl.org/rss/1.0/modules/content/}encoded','')
        atom_content=item.find(atom+'content')
        if not body and atom_content is not None and atom_content.get('type') in ('html','xhtml'):
            body=atom_content.text or ''.join(ET.tostring(n,encoding='unicode') for n in atom_content)
        rows.append(_entry({'url':link,'title':item.findtext('title') or item.findtext(atom+'title',''),
                     'html':body,'summary':item.findtext('description') or item.findtext(atom+'summary',''),
                     'published_at':item.findtext('pubDate') or item.findtext(atom+'published'),
                     'author':item.findtext('author',''),'publisher':item.findtext('source','')}))
    return rows


def _configured_page(kind, query='', account='',cursor=None):
    channel='authorized_rss' if kind=='rss' else 'authorized_api'
    specific='WI_WERSS_AUTHORIZED' if kind=='rss' else 'WI_AUTHORIZED_API_AUTHORIZED'
    if os.getenv(specific,os.getenv('WI_PROVIDER_AUTHORIZED','0'))!='1':
        _failure(channel,'AUTH_REQUIRED','此备用通道尚未确认合法数据授权，未发送请求')
    if kind == 'rss':
        url=os.getenv('WI_WERSS_FEED_URL','')
        if not url:_failure(channel,'AUTH_REQUIRED','缺少已授权订阅服务的 WI_WERSS_FEED_URL，未发送请求')
        key=os.getenv('WI_WERSS_TOKEN','')
        response=configured_get(url,key,channel,return_metadata=True)
        raw=response.get('body') if isinstance(response,dict) else response
        response_type=response.get('response_type','') if isinstance(response,dict) else 'xml'
        try:rows=rss_entries(raw)
        except (ValueError,ET.ParseError):_failure(channel,'DEGRADED','授权订阅服务未返回可解析的RSS/Atom目录',http_status=200,response_type=response_type)
        # A display-name filter cannot verify a feed's publisher. The scoped
        # fallback matches stable account identity and preserves mismatches.
        _channel_state(channel,'READY','已实际读取授权 RSS 响应；目录完整性和逐篇全文另行验证',
                       evidence={'http_status':200,'response_type':response_type,'articles_returned':len(rows),'request_sent':True})
        return {'articles':rows,'next_cursor':None,'has_more':False,'directory_complete':False,
                'provider_scope':'configured_feed_only','channel':channel}
    url=os.getenv('WI_AUTHORIZED_API_URL','')
    if not url:_failure(channel,'AUTH_REQUIRED','缺少已授权文章服务的 WI_AUTHORIZED_API_URL，未发送请求')
    params={'query':query,'account':account}
    if cursor is not None:params['cursor']=cursor
    key=os.getenv('WI_AUTHORIZED_API_TOKEN','')
    response_type=''
    try:
        response=configured_get(url+('&' if '?' in url else '?')+urlencode(params),key,channel,return_metadata=True)
        response_type=response.get('response_type','') if isinstance(response,dict) else 'application/json'
        raw=json.loads(response['body'] if isinstance(response,dict) else response)
    except (ValueError,UnicodeError):_failure(channel,'DEGRADED','授权文章 API 未返回可解析 JSON',http_status=200,response_type=response_type)
    if isinstance(raw,dict):
        error=raw.get('error') or raw.get('message') or ''
        error=json.dumps(error,ensure_ascii=False) if not isinstance(error,str) else error
        code=raw.get('code') or raw.get('error_code')
        if str(code)=='402' or re.search(r'insufficient.?quota|quota.?exhaust|quota.?exceed|额度|配额|余额不足|积分不足',str(code)+' '+error,re.I):
            _failure(channel,'QUOTA_EXHAUSTED','供应商明确报告该通道配额不足',http_status=200,response_type=response_type,platform_code=str(code)[:40])
        if str(code) in ('401','403') or re.search(r'token.?expired|invalid.?token|unauthorized|授权.*失效',error,re.I):
            _failure(channel,'AUTH_REQUIRED','供应商报告授权失效，需要更新该通道授权',http_status=200,response_type=response_type,platform_code=str(code)[:40])
        if str(code)=='429':
            _failure(channel,'RATE_LIMITED','供应商业务响应报告限流',http_status=200,response_type=response_type,platform_code='429',
                     retry_at=_retry_at(raw.get('retry_after')))
    payload=raw.get('data',raw) if isinstance(raw,dict) else raw
    rows=payload.get('articles') if isinstance(payload,dict) else payload
    if not isinstance(rows,list):_failure(channel,'DEGRADED','授权 API 合同不匹配：需要 articles 数组',http_status=200,response_type=response_type)
    next_cursor=payload.get('next_cursor') if isinstance(payload,dict) else None
    more=bool(payload.get('has_more',next_cursor is not None)) if isinstance(payload,dict) else False
    if more and (next_cursor is None or str(next_cursor)==str(cursor)):
        _failure(channel,'DEGRADED','分页游标缺失或未推进，已停止以避免无限重试',http_status=200,response_type=response_type)
    rows=[_entry(row) for row in rows]
    _channel_state(channel,'READY','已实际取得符合合同的授权 API 文章批次；逐篇正文完整性另行验证',
                   evidence={'http_status':200,'response_type':response_type,'articles_returned':len(rows),'request_sent':True})
    return {'articles':rows,'next_cursor':next_cursor,'has_more':more,'directory_complete':False,
            'provider_scope':'configured_authorized_api','channel':channel}


def configured_page(kind, query='', account='',cursor=None):
    channel='authorized_rss' if kind=='rss' else 'authorized_api'
    prefix='WI_WERSS' if kind=='rss' else 'WI_AUTHORIZED_API'
    url=os.getenv('WI_WERSS_FEED_URL' if kind=='rss' else 'WI_AUTHORIZED_API_URL','')
    key=os.getenv('WI_WERSS_TOKEN' if kind=='rss' else 'WI_AUTHORIZED_API_TOKEN','')
    authorized=os.getenv(prefix+'_AUTHORIZED',os.getenv('WI_PROVIDER_AUTHORIZED','0'))=='1'
    # This context never clears AUTH_REQUIRED by itself. It admits only one
    # ordinary provider request for a changed, explicitly configured revision;
    # only the actual parsed response can establish READY.
    with _authorization_probe(channel,url,authorized,key):
        return _configured_page(kind,query,account,cursor)


def configured_discover(kind, query='', account=''):
    return configured_page(kind,query,account)['articles']


def capabilities():
    try:
        from wi_channels import status_rows
        observed={r['channel_id']:r for r in status_rows()}
    except Exception:observed={}
    names=(('weread','微信读书授权正文'),('public_wechat','微信公开原文'),
           ('official_articles','官网同步文章'),('authorized_rss','授权 RSS / WeRSS'),
           ('authorized_api','授权文章 API'),('manual_archive','合法归档与手动导入'))
    output=[]
    for cid,name in names:
        actual=observed.get(cid,{})
        output.append({'name':name,'channel_id':cid,'status':actual.get('state','UNKNOWN'),
           'reason':actual.get('reason') or '尚未取得本通道的实际可用性证据',
           'next_allowed_condition':actual.get('next_allowed_condition',''),
           'retry_at':actual.get('retry_at'),'quota_origin':actual.get('quota_origin','unknown')})
    return output+[
      {'name':'结构化模型提取','status':'configured' if os.getenv('WI_MODEL_ENABLED')=='1' and all(os.getenv(k) for k in ('WI_MODEL_BASE_URL','WI_MODEL_API_KEY','WI_MODEL_NAME')) else 'rules_only',
       'reason':'默认本地证据规则；可选配置兼容模型，仅处理允许分析的公开文章'}]
