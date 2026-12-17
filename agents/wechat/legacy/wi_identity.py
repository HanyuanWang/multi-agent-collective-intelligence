"""Observe official website account links while authenticated channels are held.

No WeRead request, token, OCR, QR decoding or automatic identity assignment occurs
here. Official website observations supplement the immutable original scope;
they do not turn a website article into a WeChat article or prove two versions
are the same content. Fetching is ordinary public TLS/robots-aware retrieval.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import BeautifulSoup
from psycopg.types.json import Jsonb

import wi_db as db
from wi_acquisition import fetch_public, canonical_url, AcquisitionError, AccessRestricted

BJ=timezone(timedelta(hours=8))
ARTICLE_SHAPE=re.compile(r'/(?:articles?|posts?|news|insights?|research|blog|press)[^?#]*[/_-][\w\-]{3,}|/\d{4}/\d{2}/|/\d{3,}(?:\.html)?$',re.I)
FOLLOW_ASSERTION=re.compile(r'(?:关注|订阅)(?:我们(?:的)?|本机构(?:的)?|本公司(?:的)?)?(?:官方)?(?:微信)?公众号|(?:官方|本机构|本公司)(?:微信)?公众号')
QR_HINT=re.compile(r'二维码|扫码|qrcode|qr-code|weixin[-_ ]?qr|wechat[-_ ]?qr',re.I)


def _hash(value):
    if isinstance(value,bytes):return hashlib.sha256(value).hexdigest()
    if not isinstance(value,str):value=json.dumps(value,ensure_ascii=False,sort_keys=True,default=str)
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def _host(url):
    try:
        host=urlsplit(url).hostname or ''
        return host.removeprefix('www.').lower()
    except (ValueError,TypeError):return ''


def _text_key(value):return re.sub(r'\s+','',str(value)).casefold()


def stable_id_from_url(url):
    """Decode an observed public __biz; never invent IDs from account names."""
    try:
        p=urlsplit(url)
        if p.hostname!='mp.weixin.qq.com' or p.path!='/s':return ''
        raw=parse_qs(p.query).get('__biz',[''])[0]
        value=base64.b64decode(raw+'='*((4-len(raw)%4)%4),validate=True).decode('ascii')
        return 'MP_WXS_'+value if re.fullmatch(r'\d{3,24}',value) else ''
    except (ValueError,UnicodeError,TypeError):return ''


def _local_context(anchor):
    """Only local small blocks count; a distant footer label proves nothing."""
    label=anchor.get_text(' ',strip=True)
    details=' '.join(str(anchor.get(k,'')) for k in ('title','aria-label'))
    context=(label+' '+details).strip()
    parent=anchor.parent
    if parent and parent.name not in ('body','html'):
        text=parent.get_text(' ',strip=True)
        if len(text)<=300:context=text+' '+details
    return label,context.strip()


def parse_official_page(html,page_url,member):
    """Pure observation parser. Corroboration applies only to an existing ID."""
    soup=BeautifulSoup(html,'html.parser')
    original_rows=member.get('snapshot',{}).get('original_rows',[])
    whitelisted_hosts={_host(row.get('url','')) for row in original_rows if row.get('url')}
    page_host=_host(page_url)
    trusted_page=bool(page_host and page_host in whitelisted_hosts)
    known_id=member.get('stable_id','')
    account_name=member.get('account_name','')
    observed=[];articles=[];seen=set();seen_articles=set()
    for anchor in soup.select('a[href]'):
        href=anchor.get('href','')
        try:
            candidate=urljoin(page_url,href)
            p=urlsplit(candidate)
        except ValueError:continue
        if p.scheme not in ('http','https') or not p.hostname or p.username or p.password:continue
        try:url=canonical_url(candidate)
        except (AcquisitionError,ValueError):continue
        label,context=_local_context(anchor)
        if p.hostname=='mp.weixin.qq.com' and (p.path=='/s' or p.path.startswith('/s/')):
            if url in seen:continue
            seen.add(url)
            actual_id=stable_id_from_url(url)
            named=bool(account_name and _text_key(account_name) in _text_key(context))
            follow=bool(FOLLOW_ASSERTION.search(context))
            # A labeled navigation menu may say 微信公众号 rather than 关注.
            navigation=bool(anchor.find_parent(['nav','menu']))
            menu=bool(navigation and '公众号' in context and any(word in context for word in ('官方','微信')))
            same_id=bool(known_id and actual_id and known_id==actual_id)
            corroborated=bool(p.scheme=='https' and trusted_page and named and (follow or menu) and same_id)
            observed.append({'url':url,'label':label,'context':context,'observed_stable_id':actual_id,
                'existing_stable_id_matches':same_id,'account_name_in_local_context':named,
                'explicit_follow_or_menu':follow or menu,'official_whitelist_domain_matches':trusted_page,
                'state':'CORROBORATED_EXISTING_IDENTITY' if corroborated else 'CANDIDATE_LINK',
                'basis':'白名单官网局部关注/官方菜单明确指向已知账号标识；仅作既有身份佐证' if corroborated else '观察到链接；引用、页脚或名称相同不足以确认官方账号归属'})
        elif page_host and _host(url)==page_host and ARTICLE_SHAPE.search(p.path):
            if url in seen_articles or url==canonical_url(page_url):continue
            seen_articles.add(url)
            articles.append({'url':url,'title':label,'source_kind':'official',
                'observed_on':page_url,'official_whitelist_domain_matches':trusted_page,
                'eligible_for_official_acquisition':trusted_page,
                'correspondence_to_wechat':'NOT_ESTABLISHED'})
    qr=[]
    for image in soup.select('img'):
        details=' '.join(str(image.get(key,'')) for key in ('src','data-src','alt','title','class'))
        parent=image.parent.get_text(' ',strip=True) if image.parent else ''
        if QR_HINT.search(details) or (len(parent)<300 and '扫码' in parent and '微信' in parent):
            qr.append({'url':urljoin(page_url,image.get('data-src') or image.get('src','')),
                       'caption':image.get('alt') or image.get('title',''),'decoded':False})
    if any(link['state']=='CORROBORATED_EXISTING_IDENTITY' for link in observed):
        state='CORROBORATED_EXISTING_IDENTITY'
    elif observed:state='CANDIDATE_LINKS'
    elif qr:state='QR_ONLY_UNRESOLVED'
    else:state='NO_ACCOUNT_LINK_OBSERVED'
    return {'state':state,'observed_links':observed,'official_article_links':articles,
            'basis':{'page_source_kind':'official','official_whitelist_domain_matches':trusted_page,
                     'qr_observations':qr,'qr_decoded':False,'frozen_identity_modified':False,
                     'article_correspondence_verified':False,
                     'no_link_is_not_no_account':True}}


def seed_identity_jobs(scope_version=None):
    """One initial website observation per frozen member, not an expanding crawl."""
    import wi_scope
    version=scope_version or wi_scope.current_scope()['version_id']
    members=wi_scope.scope_rows(version)
    ready=[member for member in members if member.get('official_url')]
    specs=[]
    for member in ready:
        key='scope-identity:'+version+':'+member['id']
        payload={'account_id':member['id'],'scope_version':version,'mode':'official_identity_observation'}
        specs.append((hashlib.sha256(key.encode()).hexdigest()[:32],Jsonb(payload),key,member.get('source_id')))
    if specs:
        with db.connection() as conn:
            with conn.cursor() as cursor:
                cursor.executemany('''INSERT INTO jobs(id,kind,payload,dedupe_key,source_id)
                    VALUES(%s,'source_identity',%s,%s,%s) ON CONFLICT(dedupe_key) DO NOTHING''',specs)
    return {'scope_version':version,'targets':len(members),'website_jobs':len(ready),
            'without_official_url':len(members)-len(ready),'identity_assignment_automatic':False}


def _observe(member,state,request_url='',actual_url='',basis=None,links=None,articles=None,path='',digest='',request_sent=False):
    return db.one('''INSERT INTO source_identity_observations(id,member_id,scope_version,request_url,actual_url,
        state,basis,observed_links,official_article_links,raw_evidence_path,raw_evidence_hash,request_sent)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (db.uid(),member['id'],member['scope_version'],request_url,actual_url,state,Jsonb(basis or {}),
         Jsonb(links or []),Jsonb(articles or []),path,digest,request_sent))


def _reserve_host_budget(host):
    """Resource control pauses remaining work; it is never business completion."""
    from wi_runtime import consume_public_request
    # Channel and host caps are checked in one transaction. A denied channel
    # admission must not consume a host token, and vice versa.
    consume_public_request('official_identity',host=host)


def _wait_interval():
    previous=db.one('SELECT value FROM runtime_state WHERE key=%s',('identity-last-public-request',))
    stamp=(previous or {}).get('value',{}).get('timestamp',0)
    try:delay=max(0,min(3,3-(time.time()-float(stamp))))
    except (TypeError,ValueError):delay=0
    if delay:time.sleep(delay)
    db.one('''INSERT INTO runtime_state(key,value) VALUES(%s,%s) ON CONFLICT(key)
        DO UPDATE SET value=EXCLUDED.value,updated_at=now() RETURNING key''',
        ('identity-last-public-request',Jsonb({'timestamp':time.time()})))


def run_identity_job(job):
    p=job.get('payload',{})
    member=db.one('SELECT * FROM scope_members WHERE id=%s',(p.get('account_id'),))
    if not member or p.get('scope_version')!=member['scope_version']:
        return {'delivery_status':'FAILED','reason':'官网身份核对任务与冻结账号范围不匹配','observations':[]}
    url=member.get('official_url','')
    if not url:
        observation=_observe(member,'NO_OFFICIAL_URL',basis={'reason':'未登记可核对的官网；未猜测网址'})
        return {'delivery_status':'BLOCKED','reason':'缺少已登记官网，公众号身份仍待确认','observation_id':observation['id'],'observations':[]}
    try:
        _reserve_host_budget(_host(url))
        _wait_interval()
    except Exception as exc:
        if getattr(exc,'business_state','')=='PAUSED_BUDGET':
            observation=_observe(member,'PAUSED_BUDGET',request_url=url,basis={'reason':str(exc),'checkpoint':{'url':url}})
            return {'delivery_status':'PAUSED_BUDGET','channel_id':'official_identity','channel_state':'QUOTA_EXHAUSTED',
                    'retry_at':getattr(exc,'retry_at',None),'channel_scope':_host(url),
                    'reason':str(exc),'observation_id':observation['id'],'checkpoint':{'url':url},'observations':[]}
        raise
    try:
        raw=fetch_public(url,respect_robots=True)
    except Exception as exc:
        from wi_channels import record_http_result
        state=None
        if getattr(exc,'status_code',None):
            state=record_http_result('official_identity',getattr(exc,'status_code'),
                getattr(exc,'content_type',''),retry_after=getattr(exc,'retry_after',None),
                host=_host(url),reason=str(exc),evidence={'stage':getattr(exc,'stage','official_identity')})
        restricted=isinstance(exc,AccessRestricted) or 'robots' in str(exc).lower()
        observation=_observe(member,'ACCESS_RESTRICTED' if restricted else 'FETCH_FAILED',request_url=url,
            basis={'reason':str(exc),'error_type':type(exc).__name__,'access_control_bypassed':False,
                   'http_status':getattr(exc,'status_code',None),'response_type':getattr(exc,'content_type','')},request_sent=True)
        return {'delivery_status':'BLOCKED' if restricted else 'FAILED','reason':str(exc),
                'channel_id':'official_identity','channel_state':(state or {}).get('state','DEGRADED'),
                'channel_scope':_host(url),'retry_at':(state or {}).get('retry_at'),
                'retryable':not restricted and (getattr(exc,'status_code',None) or 500)>=500,
                'observation_id':observation['id'],'observations':[],'wechat_requests_sent':0}
    content=raw['body'];stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    from wi_channels import record_http_result
    record_http_result('official_identity',raw.get('status_code'),raw.get('content_type',''),host=_host(raw['url']))
    folder=db.ROOT/'runtime/identity'/member['id'];folder.mkdir(parents=True,exist_ok=True)
    evidence=folder/(stamp+'.html');evidence.write_bytes(content)
    parsed=parse_official_page(raw['text'],raw['url'],member)
    parsed['basis'].update(response_content_type=raw.get('content_type',''),http_status=raw.get('status_code'))
    observation=_observe(member,parsed['state'],url,raw['url'],parsed['basis'],parsed['observed_links'],
                         parsed['official_article_links'],str(evidence),_hash(content),True)
    jobs=[]
    for article in parsed['official_article_links']:
        if not article.get('eligible_for_official_acquisition'):
            continue
        payload={'url':article['url'],'source_kind':'official','store_content':True,
                 'account_id':member['id'],'scope_version':member['scope_version'],
                 'identity_observation_id':observation['id'],'observed_on':raw['url'],
                 'wechat_correspondence':'NOT_ESTABLISHED'}
        key='identity-official-article:'+member['scope_version']+':'+_hash(article['url'])
        item=db.enqueue('acquire',payload,key,member.get('source_id'))
        jobs.append(item['id'])
    reason=('白名单官网对既有公众号标识提供额外佐证；冻结身份未改写' if parsed['state']=='CORROBORATED_EXISTING_IDENTITY'
            else '官网身份观察已保存；公众号官方归属仍待确认，官网正文作为独立补充来源')
    return {'delivery_status':'PARTIAL','reason':reason,'observation_id':observation['id'],
            'observations':parsed['observed_links'],'identity_state':parsed['state'],
            'official_article_jobs':jobs,'official_article_links_observed':len(parsed['official_article_links']),
            'wechat_requests_sent':0,'directory_complete':False,'frozen_identity_modified':False}
