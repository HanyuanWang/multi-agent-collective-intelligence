"""Bounded public search and ordinary robots-aware evidence reads. No model calls."""
from __future__ import annotations
import hashlib,json,re
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlencode,urlsplit
from xml.etree import ElementTree as ET
from bs4 import BeautifulSoup
import wi_db as db
import wi_channels as channels
from wi_acquisition import fetch_public,canonical_url


def digest(value):
    if not isinstance(value,str):value=json.dumps(value,ensure_ascii=False,sort_keys=True,default=str)
    return hashlib.sha256(value.encode()).hexdigest()


def origin(url):return (urlsplit(url).hostname or '').lower().removeprefix('www.')


def inherited_hold(url):
    """A new research budget is never a way around known source restrictions."""
    host=origin(url)
    rows=db.rows("""SELECT * FROM channel_host_holds WHERE channel_id IN
        ('official_articles','official_identity','public_wechat','public_rss','article_body','verification_reads')
        AND host=ANY(%s) AND state IN ('AUTH_REQUIRED','RATE_LIMITED') ORDER BY updated_at DESC""",
        ([host,'www.'+host],))
    active=[]
    for row in rows:
        if row['state']=='RATE_LIMITED' and row.get('retry_at') is not None:
            try:
                due=row['retry_at']
                if isinstance(due,str):due=datetime.fromisoformat(due.replace('Z','+00:00'))
                if due.tzinfo is not None and due<=datetime.now(timezone.utc):continue
            except (ValueError,TypeError,AttributeError):pass
        active.append(row)
    if active:
        row=active[0]
        raise channels.ChannelBlocked('verification_reads',row['state'],
            '继承来源既有访问限制；新核验通道不重复探测受限来源',row.get('retry_at'),
            row.get('next_allowed_condition','来源合法允许访问后再核验'),urlsplit(url).hostname,
            admission_blocked=True)


def save_search(run_id,claim_id,query,provider,results,status='SUCCESS',job_id=None,
                http_status=None,response_type=None,error=''):
    safe=[{'url':canonical_url(r['url']),'title':str(r.get('title',''))[:1000],
           'snippet':str(r.get('snippet',''))[:4000]} for r in results if r.get('url')]
    return db.one('''INSERT INTO verification_searches(id,run_id,claim_id,job_id,query,provider,status,
        http_status,response_type,results,evidence_hash,error) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        RETURNING *''',(db.uid(),run_id,claim_id,job_id,query,provider,status,http_status,response_type,
        db.Jsonb(safe),digest(safe),channels.sanitize(error)))


def relevant_results(query,results,subjects=None):
    """HTTP200 RSS is transport success, never evidence of query relevance."""
    if subjects is None:
        quoted=re.search(r'^"([^"]+)"',query)
        subjects=[quoted[1]] if quoted else [re.split(r'\s+(?:official|funding|financing|Series)\b',query,1,flags=re.I)[0]]
    subjects=[str(name).strip() for name in subjects if len(str(name).strip())>=2]
    selected=[]
    for item in results:
        title=str(item.get('title',''));text=title+' '+str(item.get('snippet',''))
        if re.search(r'字典|词典|拼音|笔顺|组词|汉语|释义|的意思|的解释|\bdictionary\b|\bdefinition\b|word meaning',title,re.I):continue
        for name in subjects:
            pattern=r'(?<![A-Za-z0-9])'+re.escape(name)+r'(?![A-Za-z0-9])'
            if not re.search(pattern,text,re.I):continue
            body=re.sub(pattern,' ',text,flags=re.I)
            business=re.search(r'公司|融资|募资|投资|人工智能|模型|机器人|软件|平台|研发|创业|生成|科技|官网|芯片|生物|医疗|\b(?:AI|company|startup|software|funding|financing|raises?|raised|platform|model|Series|technology|official|billing|payments?|pricing|revenue|robotics?|semiconductor|biotech|cloud|API)\b',body,re.I)
            host=origin(item.get('url',''));brand=re.sub(r'[^A-Za-z0-9]','',name).lower()
            own_domain=bool(brand and host.split('.')[0].lower()==brand)
            if business or own_domain:selected.append(item);break
    return selected


def search(run_id,claim_id,query,job_id=None,subjects=None):
    existing=db.one("SELECT * FROM verification_searches WHERE run_id=%s AND query=%s AND status='SUCCESS' ORDER BY searched_at DESC LIMIT 1",
                    (run_id,query))
    if existing:
        filtered=relevant_results(query,existing['results'],subjects)
        if filtered:return {**existing,'results':filtered}
        save_search(run_id,claim_id,query,'cached_search_relevance_review',existing['results'],
                    status='IRRELEVANT_RESULTS',job_id=job_id,http_status=existing['http_status'],
                    response_type=existing['response_type'],error='旧RSS响应与完整主体无关；保留原目录，未读取任何结果页')
        return None
    channels.consume_request('verification_search',host='www.bing.com')
    parameters={'q':query,'format':'rss'}
    if re.search(r'[\u4e00-\u9fff]',query):parameters.update(mkt='zh-CN',setlang='zh-Hans')
    url='https://www.bing.com/search?'+urlencode(parameters)
    try:
        raw=fetch_public(url,timeout=18,max_bytes=2*1024*1024)
        root=ET.fromstring(raw['body'])
        if root.tag.lower() not in ('rss','feed'):raise ValueError('搜索入口返回非RSS目录，未当作查询成功')
        results=[]
        for item in root.findall('.//item'):
            link=(item.findtext('link') or '').strip()
            if link.startswith(('https://','http://')):
                results.append({'url':link,'title':item.findtext('title') or '',
                                'snippet':BeautifulSoup(item.findtext('description') or '','html.parser').get_text(' ',strip=True)})
        filtered=relevant_results(query,results,subjects)
        folder=db.ROOT/'runtime'/'verification'/run_id;folder.mkdir(parents=True,exist_ok=True)
        path=folder/('search-'+digest(query)+'.json')
        if not path.exists():path.write_text(json.dumps({'query':query,'requested_url':url,'response_url':raw['url'],
            'http_status':raw['status_code'],'response_type':raw['content_type'],
            'channel_title':root.findtext('./channel/title'),'channel_link':root.findtext('./channel/link'),
            'raw_results':results,'relevant_count':len(filtered),'query_truncated_locally':False},ensure_ascii=False,indent=2),encoding='utf-8')
        valid=bool(filtered)
        channels.record_http_result('verification_search',raw['status_code'],raw['content_type'],
            category='' if valid else 'parse_error',reason='实际搜索返回相关候选' if valid else '搜索HTTP200但结果与完整主体无关，未读取无关结果页',
            evidence={'query_hash':digest(query),'result_count':len(results),'relevant_count':len(filtered),
                      'request_sent':True,'raw_evidence_path':str(path)})
        saved=save_search(run_id,claim_id,query,'bing_public_rss',filtered if valid else results,
                           status='SUCCESS' if valid else 'IRRELEVANT_RESULTS',job_id=job_id,
                           error='' if valid else '完整主体不匹配或结果仅为字典等无关页面；HTTP200不等于有效搜索',
                           http_status=raw['status_code'],response_type=raw['content_type'])
        return saved if valid else None
    except channels.ChannelBlocked:raise
    except Exception as exc:
        code=getattr(exc,'status_code',None)
        save_search(run_id,claim_id,query,'bing_public_rss',[],status='FAILED',job_id=job_id,
                    http_status=code,response_type=getattr(exc,'content_type',None),error=str(exc))
        if code in (401,403,429):
            outcome=channels.record_http_result('verification_search',code,getattr(exc,'content_type',''),
                retry_after=getattr(exc,'retry_after',None),evidence={'query_hash':digest(query),'request_sent':True})
            raise channels.ChannelBlocked('verification_search',outcome['state'],str(exc),
                outcome.get('retry_at'),outcome.get('next_allowed_condition','')) from exc
        return None


def text_document(html,url,title=''):
    soup=BeautifulSoup(html,'html.parser')
    title=title or (soup.title.get_text(' ',strip=True) if soup.title else '')
    def meta(name):
        node=soup.find('meta',attrs={'property':name}) or soup.find('meta',attrs={'name':name})
        return node.get('content','') if node else None
    published=meta('article:published_time') or meta('date')
    site_name=meta('og:site_name')
    brands=[]
    for anchor in soup.select('header a[href],nav a[href]'):
        href=anchor.get('href','')
        if href not in ('/','https://'+urlsplit(url).netloc+'/'):continue
        label=anchor.get('aria-label') or anchor.get_text(' ',strip=True)
        image=anchor.find('img')
        if image and not label:label=image.get('alt','')
        if label:brands.append({'name':label,'href':'https://'+urlsplit(url).netloc+'/',
                               'location':'site_navigation_brand','observed_in':'actual_html'})
    body=soup.select_one('article,main,[itemprop="articleBody"]') or soup.body or soup
    for node in body.select('script,style,nav,footer,form,aside,noscript,.related-posts,.share'):
        node.decompose()
    paragraphs=[]
    for node in body.select('p,li,h1,h2,h3,td,blockquote'):
        text=node.get_text(' ',strip=True)
        if text and not any(parent.name in ('p','li','td','blockquote') for parent in node.parents if parent is not body):
            paragraphs.append({'id':'p'+str(len(paragraphs)+1),'text':text})
    if not paragraphs:
        paragraphs=[{'id':'p1','text':body.get_text(' ',strip=True)}]
    return {'url':url,'title':title,'site_name':site_name,'brand_anchors':brands,'published_at':published,'paragraphs':paragraphs,
            'text':'\n\n'.join(p['text'] for p in paragraphs)}


def store_source(run_id,url,document,http_status,response_type,access_status='READ',
                 proof=None,source_tier='UNCLASSIFIED',publisher=''):
    url=canonical_url(url)
    text=document.get('text') or '\n\n'.join(p['text'] for p in document.get('paragraphs',[]))
    text_hash=digest(text)
    # Explicit republication attribution identifies an origin group; identical
    # text also collapses cross-domain copies. Domain count is never a vote.
    group='text:'+text_hash
    original=document.get('original_source_url')
    if original:group='origin:'+canonical_url(original)
    folder=db.ROOT/'runtime'/'verification'/run_id;folder.mkdir(parents=True,exist_ok=True)
    path=folder/(digest(url+'|'+text_hash)+'.json')
    payload={'url':url,'observed_at':datetime.now(timezone.utc).isoformat(),
             'http_status':http_status,'response_type':response_type,'document':document,'proof':proof or {}}
    if not path.exists():path.write_text(json.dumps(payload,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    return db.one('''INSERT INTO verification_sources(id,run_id,url,canonical_url,title,publisher,published_at,
        http_status,response_type,access_status,source_tier,independence_group,text_hash,document,raw_evidence_path)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(run_id,canonical_url,text_hash) DO UPDATE SET canonical_url=EXCLUDED.canonical_url RETURNING *''',
        (db.uid(),run_id,url,url,document.get('title',''),publisher,document.get('published_at'),http_status,
         response_type,access_status,source_tier,group,text_hash,db.Jsonb(document),str(path)))


def read_source(run_id,url):
    url=canonical_url(url)
    old=db.one("SELECT * FROM verification_sources WHERE run_id=%s AND canonical_url=%s ORDER BY accessed_at DESC LIMIT 1",(run_id,url))
    if old:return old
    inherited_hold(url)
    channels.consume_request('verification_reads',host=urlsplit(url).hostname)
    try:
        raw=fetch_public(url,respect_robots=True,timeout=18,max_bytes=4*1024*1024)
        if 'html' not in raw['content_type'] and 'text/plain' not in raw['content_type']:
            return store_source(run_id,url,{},raw['status_code'],raw['content_type'],access_status='UNSUPPORTED_FORMAT')
        document=text_document(raw['text'],raw['url'])
        document['access_proof']={'method':'runtime_http','request_sent':True,
                                  'response_sha256':hashlib.sha256(raw['body']).hexdigest()}
        result=store_source(run_id,raw['url'],document,raw['status_code'],raw['content_type'])
        channels.record_http_result('verification_reads',raw['status_code'],raw['content_type'],
            evidence={'source_id':result['id'],'request_sent':True},host=urlsplit(raw['url']).hostname)
        return result
    except channels.ChannelBlocked:raise
    except Exception as exc:
        code=getattr(exc,'status_code',None)
        if code in (401,403,429):
            channels.record_http_result('verification_reads',code,getattr(exc,'content_type',''),
                retry_after=getattr(exc,'retry_after',None),host=urlsplit(url).hostname,
                evidence={'request_sent':True,'failure_stage':getattr(exc,'stage','article_request')})
        return store_source(run_id,url,{'error':channels.sanitize(str(exc)),
            'failure_stage':getattr(exc,'stage','public_source_read')},code,getattr(exc,'content_type',None),
            access_status='ACCESS_RESTRICTED' if code in (401,403,429) or 'robots' in str(exc) else 'READ_FAILED')
