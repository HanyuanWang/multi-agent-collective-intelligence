"""Article-first quality levels and actual data growth, not queue-size progress.

No HTTP requests, identity binding, raw article mutation or scope replacement.
Official original stories may be complete useful text but are not WeChat reprints.
"""
from __future__ import annotations
import hashlib,json,re,sys
from functools import lru_cache
from collections import Counter,defaultdict,OrderedDict
from concurrent.futures import ThreadPoolExecutor
from threading import RLock
from time import monotonic,perf_counter,thread_time,process_time
from contextvars import ContextVar
from copy import deepcopy
from html import unescape
from datetime import datetime,timezone,timedelta
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
sys.path[:0]=[str(Path(__file__).resolve().parent.parent/'.local-deps'),str(Path(__file__).resolve().parent)]
from bs4 import BeautifulSoup
import wi_db as db
from wi_acquisition import canonical_url,is_directory_url

VERSION='article-quality-1.2'
METRICS_VERSION='article-acquisition-metrics-1.4'
METRICS_RUNTIME_VERSION='article-growth-read-20261112.4'
_RUNTIME_SOURCE_SHA256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
BJ=timezone(timedelta(hours=8));COMPLETE={'FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL'}
CREDIT=re.compile(r'(?:^|\n)\s*(?:本文(?:转载|转自|来源)|转载自|转自|文章(?:来源|转载)|来源[：:]|(?:this article (?:was |is )?)?(?:reprinted from|originally published))',re.I)
BAD_SCOPE={'DIGEST_INDEX','INTRO_ONLY','UNREAD_DOCUMENT_PLACEHOLDER'}


def digest(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
def _j(value):return db.Jsonb(json.loads(json.dumps(value,ensure_ascii=False,default=str)))


def url_key(url):return _url_key(str(url))


@lru_cache(maxsize=65536)
def _url_key(url):
    try:return canonical_url(url)
    except (ValueError,TypeError,RuntimeError):return ''


def wechat_link_key(url):return _wechat_link_key(str(url))


@lru_cache(maxsize=65536)
def _wechat_link_key(url):
    try:
        # canonical_url does not map other hosts to mp.weixin.qq.com. Avoid
        # running every research/document classifier for unrelated URLs.
        if urlsplit(url.strip()).hostname!='mp.weixin.qq.com':return ''
        # Share the exact discovery validator; a title is not required for a
        # saved original link, and concatenated prose is never a short ID.
        from wi_article_search import normalize_result
        row=normalize_result({'url':str(url)})
        return row['canonical_url'] if row and row['source_kind']=='wechat' else ''
    except (ValueError,TypeError,RuntimeError):return ''


def is_wechat_url(url):return bool(wechat_link_key(url))


def _doc(row):
    doc=row.get('document') or row
    meta={**row.get('metadata',{}),**doc.get('metadata',{})}
    return doc,meta


def failure_kind(document):
    meta=document.get('metadata',{}) or {};status=document.get('integrity_status','');error=str(document.get('error') or meta.get('error') or '')
    code=meta.get('http_status');category=meta.get('category','')
    if category in ('database_write_failed','storage_failed'):return 'DATABASE_WRITE_FAILED'
    if code in (404,410) or re.search(r'已删除|已被发布者删除|不存在|deleted|not found',error,re.I):return 'PAGE_DELETED_OR_NOT_FOUND'
    if code==401 or category in ('auth_expired','not_configured','authorization_required'):return 'AUTHORIZATION_REQUIRED'
    if code==429 or category=='rate_limited':return 'RATE_LIMITED'
    if category=='verification_required' or status=='ACCESS_RESTRICTED' or re.search(r'验证码|验证|captcha|robots|访问限制',error,re.I):return 'ACCESS_RESTRICTED'
    if code==403:return 'ACCESS_DENIED'
    if status=='PARSE_FAILED' and code==200:return 'PARSE_FAILED'
    if code and not 200<=int(code)<300:return 'HTTP_ERROR'
    if error:return 'NETWORK_OR_TOOL_ERROR'
    if status in ('TITLE_ONLY','PARTIAL_CONTENT','PARSE_FAILED'):return 'BODY_NOT_OBTAINED'
    return ''


# Cache only the tiny credit result, never raw HTML or a mutable document.
# All content used by the parser is hashed, so same-ID edits invalidate it.
_CREDIT_CACHE=OrderedDict()
_CREDIT_CACHE_LOCK=RLock()
_CREDIT_CACHE_LIMIT=1024


def _original_credit(doc):
    """An observed credit and original link are both needed, not a reprint flag."""
    text=doc.get('markdown') or '\n'.join(p.get('text','') for p in doc.get('paragraphs',[]))
    supplied=doc.get('original_url') or '';html=doc.get('html','')
    # Most documents have no credit. Keep these out of the bounded HTML cache.
    if not (is_wechat_url(supplied) and CREDIT.search(text)) and not re.search(
            r'本文(?:转载|转自|来源)|转载自|转自|文章(?:来源|转载)|来源[：:]|reprinted from|originally published',text+'\n'+html,re.I):return '',{}
    key=(supplied,hashlib.sha256(text.encode()).digest(),hashlib.sha256(html.encode()).digest())
    with _CREDIT_CACHE_LOCK:
        if key in _CREDIT_CACHE:
            result=_CREDIT_CACHE[key];_CREDIT_CACHE.move_to_end(key)
            return result[0],dict(result[1])
    original,credit=_parse_original_credit(text,supplied,html)
    result=(original,tuple(credit.items()))
    with _CREDIT_CACHE_LOCK:
        _CREDIT_CACHE[key]=result;_CREDIT_CACHE.move_to_end(key)
        while len(_CREDIT_CACHE)>_CREDIT_CACHE_LIMIT:_CREDIT_CACHE.popitem(last=False)
    return original,dict(result[1])


def _parse_original_credit(text,supplied,html):
    if is_wechat_url(supplied) and CREDIT.search(text):
        quote=next((p for p in text.splitlines() if CREDIT.search(p)), '')
        return wechat_link_key(supplied),{'method':'explicit_original_link_and_article_credit','quote':quote}
    if not re.search(r'本文(?:转载|转自|来源)|转载自|转自|文章(?:来源|转载)|来源[：:]|reprinted from|originally published',text+'\n'+html,re.I):return '',{}
    if html:
        # HTMLParser decodes attribute character references, and urlsplit
        # removes ASCII tabs/newlines. If even that text has no WeChat host,
        # no anchor can qualify; otherwise retain the exact original parser.
        decoded=unescape(html).translate({9:None,10:None,13:None})
        if 'mp.weixin.qq.com' not in decoded.lower():return '',{}
        soup=BeautifulSoup(html,'html.parser')
        for a in soup.select('a[href]'):
            if not is_wechat_url(a.get('href','')):continue
            block=a.find_parent(['p','blockquote'])
            quote=block.get_text(' ',strip=True) if block else ''
            if quote and len(quote)<=1200 and CREDIT.search(quote):
                return wechat_link_key(a['href']),{'method':'same_paragraph_explicit_credit_link','quote':quote}
    return '',{}



@lru_cache(maxsize=1024)
def _archive_sha256(path,size,mtime_ns,ctime_ns=None):
    value=hashlib.sha256()
    with Path(path).open('rb') as source:
        for chunk in iter(lambda:source.read(1024*1024),b''):value.update(chunk)
    return value.hexdigest()


def _load_source_versions(rows,conn):
    references=set()
    for row in rows:
        doc=row.get('document',row);meta=doc.get('metadata',{}) or {};proof=meta.get('offline_reparse')
        if not isinstance(proof,dict) or doc.get('acquisition_method')!='public_snapshot_reparse':continue
        aid=proof.get('source_article_id');version=proof.get('source_version')
        if aid==row.get('id') and type(version) is int and version>0:references.add((aid,version))
    if not references:return []
    references=sorted(references);placeholders=','.join(['(%s,%s)']*len(references))
    return conn.execute('SELECT article_id,version,content_hash,document FROM article_versions WHERE (article_id,version) IN ('+placeholders+')',
                        tuple(value for pair in references for value in pair)).fetchall()


def validate_offline_source_response(row,versions,*,archive_root=None):
    """Verify real immutable source evidence; no metadata boolean is trusted."""
    doc,meta=_doc(row);proof=meta.get('offline_reparse') or {};history=meta.get('original_http_evidence') or {}
    invalid=lambda reason:{'verified':False,'reason':reason}
    if not isinstance(proof,dict) or not isinstance(history,dict):return invalid('MALFORMED_PROVENANCE')
    if (doc.get('acquisition_method')!='public_snapshot_reparse' or meta.get('request_sent') is not False
            or type(meta.get('network_requests')) is not int or meta.get('network_requests')!=0):return invalid('NOT_EXPLICIT_OFFLINE_OPERATION')
    source_id=proof.get('source_article_id');source_version=proof.get('source_version')
    if not row.get('id') or source_id!=row['id'] or type(source_version) is not int:return invalid('SOURCE_ID_VERSION_MISSING_OR_MISMATCH')
    values=versions.values() if isinstance(versions,dict) else versions
    source=next((item for item in values if item.get('article_id')==source_id and item.get('version')==source_version),None)
    if not source:return invalid('IMMUTABLE_SOURCE_VERSION_NOT_PROVIDED')
    old=source['document'];oldmeta=old.get('metadata',{}) or {}
    if (source['content_hash']!=proof.get('source_content_hash') or digest(old)!=proof.get('source_document_hash')):return invalid('IMMUTABLE_SOURCE_HASH_MISMATCH')
    urls=[row.get('url') or doc.get('url'),doc.get('url'),old.get('url'),history.get('url')]
    if any(not value for value in urls) or len({url_key(value) for value in urls})!=1:return invalid('SOURCE_URL_MISMATCH')
    if oldmeta.get('http_status')!=200 or history.get('http_status')!=200 or oldmeta.get('content_storage_allowed') is not True:return invalid('NO_VERIFIED_ORIGINAL_PUBLIC_200')
    if old.get('integrity_status')=='ACCESS_RESTRICTED':return invalid('ORIGINAL_RESPONSE_RESTRICTED')
    observed=_date(old.get('collected_at'));current=_date(meta.get('observed_at'))
    if not observed or not current or observed>current or _date(history.get('response_observed_at'))!=observed:return invalid('ORIGINAL_OBSERVATION_TIME_MISSING_OR_MISMATCH')
    expected=history.get('response_sha256')
    if not re.fullmatch('[a-f0-9]{64}',str(expected or '')) or expected!=oldmeta.get('response_sha256') or expected!=meta.get('response_sha256'):return invalid('RESPONSE_HASH_MISMATCH')
    try:
        path=Path(history.get('response_archive_path') or '').resolve();base=(Path(archive_root) if archive_root else db.ROOT/'runtime'/'public-responses').resolve()
        old_path=Path(oldmeta.get('public_response_path') or '').resolve();current_path=Path(meta.get('public_response_path') or '').resolve()
        if not path.is_relative_to(base) or path!=old_path or path!=current_path or not path.is_file():return invalid('ARCHIVE_PATH_MISMATCH_OR_OUTSIDE_PUBLIC_ROOT')
        stat=path.stat()
        if _archive_sha256(str(path),stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns)!=expected:return invalid('ACTUAL_ARCHIVE_BYTES_HASH_MISMATCH')
    except (OSError,ValueError,RuntimeError):return invalid('ARCHIVE_UNAVAILABLE')
    return {'verified':True,'basis':'IMMUTABLE_VERSION_AND_MATCHING_ARCHIVE_BYTES',
        'document_hash':digest(doc),'url':url_key(doc['url']),'source_article_id':source_id,'source_version':source_version,
        'source_content_hash':source['content_hash'],'response_sha256':expected,
        'response_observed_at':observed.isoformat(),'archive_path':str(path),'current_request_sent':False,'current_http_status':None}


def assess_article(row,*,trust_stored_status=False,source_response_provenance=None):
    doc,meta=_doc(row);url=row.get('url') or doc.get('url','');kind=row.get('source_kind') or doc.get('source_kind','')
    status=row.get('integrity_status') or doc.get('integrity_status','TITLE_ONLY')
    checks=doc.get('integrity_checks',{}) or {};body=doc.get('markdown') or '\n'.join(p.get('text','') for p in doc.get('paragraphs',[]))
    readable=bool((row.get('analysis_allowed') or doc.get('analysis_allowed')) and status in COMPLETE
                  and (body.strip() or trust_stored_status) and meta.get('completeness_scope') not in BAD_SCOPE
                  and checks.get('not_directory_page',True))
    media=readable and status=='FULL_VERIFIED'
    auth_session=bool(meta.get('authenticated_read'))
    storage=meta.get('content_storage_allowed') is True or auth_session
    permission=('METADATA_ONLY' if meta.get('content_storage_allowed') is False else
                meta.get('permission_state') or ('AUTHORIZED_LOCAL_STORAGE' if storage else 'UNKNOWN'))
    if status=='ACCESS_RESTRICTED':permission='ACCESS_RESTRICTED'
    available=readable and storage and permission not in ('METADATA_ONLY','ACCESS_RESTRICTED')
    actual=bool(meta.get('http_status')==200 or auth_session)
    historic=bool(source_response_provenance and source_response_provenance.get('verified') is True
                  and source_response_provenance.get('document_hash')==digest(doc)
                  and source_response_provenance.get('url')==url_key(url))
    original,credit=_original_credit(doc)
    live_wechat=kind=='wechat' and is_wechat_url(url) and actual
    account_key=str(meta.get('wechat_biz') or parse_qs(urlsplit(url).query).get('__biz',[''])[0] or meta.get('weread_book_id') or '') if is_wechat_url(url) else ''
    reasons=[]
    if live_wechat and available and media:
        level=1;relation='WECHAT_PUBLISHED_DOCUMENT';original=wechat_link_key(url)
        reasons.append('已取得微信原始链接对应正文，结构与已知媒体检查通过；不等于作者原创或事实独立核实')
    elif kind!='wechat' and available and original and credit and actual:
        level=2;relation='EXPLICIT_WECHAT_REPRINT'
        reasons.append('实际公开响应含完整文字及可定位的公众号原始出处；保留转载标识和媒体缺口')
    elif body.strip() or doc.get('summary') or doc.get('snippet') or row.get('snippet') or readable:
        level=3
        relation='WECHAT_TEXT_ASSETS_PENDING' if live_wechat and available else 'AUTHORIZED_ARCHIVE' if kind=='manual' else 'OFFICIAL_INDEPENDENT_CONTENT' if kind in ('official','website','official_website') else 'PARTIAL_OR_REPORTED_CONTENT'
        reasons.append('官网独立报道不是已验证公众号转载' if relation=='OFFICIAL_INDEPENDENT_CONTENT' else
                       '公众号文字可读，已知媒体仍待完整性核验' if relation=='WECHAT_TEXT_ASSETS_PENDING' else
                       '本地合法归档按提供文件范围核验，不冒充本轮原站实时采集' if relation=='AUTHORIZED_ARCHIVE' else
                       '仅部分、摘要或可追溯报道；未证明公众号全文')
    else:
        level=4;relation='TITLE_DATE_LINK_ONLY';reasons.append('仅保存标题/时间/链接或失败线索，未取得可分析正文')
    if not storage:reasons.append('正文保存权限未明确，或仅获元数据权限；不计合法可用全文')
    if readable and not media:reasons.append('文字完整与媒体完整分开，不能据文字可分析宣称整篇完整')
    return {'policy_version':VERSION,'quality_level':level,'content_relation':relation,'text_complete':available,
            'structural_text_complete':readable,'media_complete':media and available,'original_wechat_url':original,
            'permission_state':permission,'account_attribution_status':'VERIFIED' if meta.get('account_identity_verified') is True else 'PENDING',
            'account_key':account_key,'actual_successful_response':actual,'live_wechat_response':live_wechat,
            'source_response_provenance_verified':actual or historic,
            'failure_kind':failure_kind({**doc,'integrity_status':status}), 'reasons':reasons,
            'evidence':{'original_credit':credit,'integrity_status':status,'http_status':meta.get('http_status'),
                        'response_type':meta.get('content_type'),'acquisition_method':doc.get('acquisition_method') or meta.get('provider') or doc.get('provider'),
                        'authenticated_read':auth_session,'media_scope':'known_assets' if media else 'assets_pending',
                        'scope':'provided_archive' if kind=='manual' else 'public_or_authorized_response',
                        'fact_verification':'NOT_IMPLIED','historical_source_response':source_response_provenance if historic else {},
                        'source_response_scope':'CURRENT_RESPONSE' if actual else 'VERIFIED_HISTORICAL_ARCHIVE' if historic else 'UNVERIFIED'}}


def evaluate_eligibility(row):
    """A source-backed non-article decision, independent of account mapping."""
    doc,meta=_doc(row);prepared={**doc,**{key:row[key] for key in ('url','title','source_kind','integrity_status') if key in row}}
    try:
        from wi_body_recovery import article_eligibility
    except ImportError:
        return {'article_eligible':None,'kind':'UNKNOWN','reason':'文章角色判定模块尚未就绪，未知不作排除','evidence_quotes':[],'reviewer_version':'not_available'}
    result=article_eligibility(prepared)
    if not isinstance(result,dict):raise ValueError('文章角色判定必须返回可追溯记录')
    result={**result,'article_eligible':result.get('article_eligible'),
            'kind':result.get('kind') or 'UNKNOWN','reason':result.get('reason') or '未形成可验证排除理由',
            'evidence_quotes':result.get('evidence_quotes') or [],'reviewer_version':result.get('reviewer_version') or 'unspecified'}
    if result['article_eligible'] not in (True,False,None):raise ValueError('文章适用性必须为true/false/null')
    original='\n'.join([str(doc.get('markdown') or ''),*[str(p.get('text') or '') for p in doc.get('paragraphs',[])]])
    if result['article_eligible'] is False:
        quotes=result['evidence_quotes']
        if not quotes or any(not isinstance(quote,str) or not quote.strip() or quote not in original for quote in quotes):
            return {'article_eligible':None,'kind':'UNKNOWN','reason':'非文章排除缺可定位原文引句；保留未知，不以规则猜测删除成果',
                    'evidence_quotes':[],'reviewer_version':result['reviewer_version']}
    return result


def eligibility_policy_version():
    try:
        from wi_body_recovery import ELIGIBILITY_VERSION
        return ELIGIBILITY_VERSION
    except ImportError:return None


def _insert_eligibility(conn,row,result):
    return conn.execute('''INSERT INTO article_eligibility_reviews(id,article_id,article_version,document_hash,
        article_eligible,kind,reason,evidence_quotes,reviewer_version,review_hash)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(article_id,article_version,document_hash,reviewer_version,review_hash) DO NOTHING RETURNING id''',
        (db.uid(),row['id'],row['version'],digest(row['document']),result['article_eligible'],result['kind'],result['reason'],
         _j(result['evidence_quotes']),result['reviewer_version'],digest(result))).fetchone()


def record_article_eligibility(article_id):
    with db.connection() as conn:
        row=conn.execute('SELECT * FROM articles WHERE id=%s',(article_id,)).fetchone()
        if not row:raise LookupError('文章不存在')
        result=evaluate_eligibility(row);_insert_eligibility(conn,row,result)
    return result


def record_article_quality(article_id,attempted_document=None,job_id=None,attempt_number=None):
    row=db.one('SELECT * FROM articles WHERE id=%s',(article_id,))
    if not row:raise LookupError('文章不存在')
    with db.connection() as conn:versions=_load_source_versions([row],conn)
    provenance=validate_offline_source_response(row,versions)
    result=assess_article(row,source_response_provenance=provenance);key=digest(row['document'])
    fields=('quality_level','content_relation','text_complete','media_complete','original_wechat_url','permission_state','account_attribution_status','account_key')
    stored=db.one('''INSERT INTO article_quality_assessments(id,article_id,article_version,policy_version,document_hash,
        quality_level,content_relation,text_complete,media_complete,original_wechat_url,permission_state,account_attribution_status,account_key,reasons,evidence)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(article_id,article_version,policy_version,document_hash) DO UPDATE SET article_id=EXCLUDED.article_id RETURNING *''',
        (db.uid(),article_id,row['version'],VERSION,key,*[result[k] for k in fields],_j(result['reasons']),_j(result['evidence'])))
    if attempted_document is not None:record_attempt(attempted_document,article_id=article_id,job_id=job_id,attempt_number=attempt_number)
    record_article_eligibility(article_id)
    return stored


def record_attempt(doc,article_id=None,job_id=None,attempt_number=None):
    from wi_channels import sanitize
    meta=doc.get('metadata',{}) or {};url=doc.get('url','');code=meta.get('http_status')
    sent=meta.get('request_sent') if isinstance(meta.get('request_sent'),bool) else True if code is not None or meta.get('authenticated_read') else None
    evidence=sanitize({'error':doc.get('error',''),'failure_stage':meta.get('failure_stage'),'attempt_number':attempt_number,
                       'category':meta.get('category'),'integrity_status':doc.get('integrity_status'),
                       'request_send_state':'CONFIRMED_SENT' if sent is True else 'CONFIRMED_NOT_SENT' if sent is False else 'UNKNOWN_NO_RESPONSE',
                       'observation_scope':'this_attempt_not_previous_good_body'})
    return db.one('''INSERT INTO article_acquisition_observations(id,article_id,job_id,url,idempotency_key,
        actual_request_sent,http_status,response_type,failure_kind,permission_state,raw_evidence_path,evidence)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(idempotency_key) DO UPDATE SET idempotency_key=EXCLUDED.idempotency_key RETURNING *''',
        (db.uid(),article_id,job_id,url,digest([job_id,url,doc.get('content_hash'),evidence,code,meta.get('observed_at')]),
         sent,code,meta.get('content_type') or '',failure_kind(doc),
         assess_article(doc)['permission_state'],str(meta.get('raw_evidence_path') or ''),_j(evidence)))


def backfill_article_quality():
    """One connection, insert-only ratings for current immutable body versions."""
    inserted=0;eligibility_inserted=0;excluded=0;fields=('quality_level','content_relation','text_complete','media_complete','original_wechat_url','permission_state','account_attribution_status','account_key')
    with db.connection() as conn:
        rows=conn.execute('SELECT * FROM articles WHERE duplicate_of IS NULL ORDER BY id').fetchall()
        versions=_load_source_versions(rows,conn)
        for row in rows:
            provenance=validate_offline_source_response(row,versions)
            result=assess_article(row,source_response_provenance=provenance)
            saved=conn.execute('''INSERT INTO article_quality_assessments(id,article_id,article_version,policy_version,document_hash,
                quality_level,content_relation,text_complete,media_complete,original_wechat_url,permission_state,account_attribution_status,account_key,reasons,evidence)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(article_id,article_version,policy_version,document_hash) DO NOTHING RETURNING id''',
                (db.uid(),row['id'],row['version'],VERSION,digest(row['document']),*[result[k] for k in fields],_j(result['reasons']),_j(result['evidence']))).fetchone()
            inserted+=bool(saved)
            eligibility=evaluate_eligibility(row);eligibility_inserted+=bool(_insert_eligibility(conn,row,eligibility))
            excluded+=eligibility['article_eligible'] is False
    return {'assessed':len(rows),'quality_rows_inserted':inserted,'existing_quality_rows_reused':len(rows)-inserted,
            'eligibility_reviews_inserted':eligibility_inserted,'excluded_non_article_materials':excluded,
            'new_articles_from_this_operation':0,'raw_articles_modified':0,'network_requests':0,'policy_version':VERSION}


def _date(value):
    if not value:return None
    if isinstance(value,datetime):return value if value.tzinfo else value.replace(tzinfo=BJ)
    try:
        parsed=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=BJ)
    except ValueError:return None


def _eligible(url,title,meta,*,body_evidence=False):
    if not url:return bool(meta.get('review_id') or meta.get('weread_review_id')) and bool(title)
    if not url_key(url) or not title or title==url:return False
    if urlsplit(url).hostname=='mp.weixin.qq.com':return is_wechat_url(url)
    return body_evidence or not (is_directory_url(url) or meta.get('completeness_scope') in BAD_SCOPE or
                re.search(r'^/(?:about(?:-us)?|contact(?:-us)?|privacy|terms|faq)/?$',urlsplit(url).path,re.I))


@lru_cache(maxsize=32768)
def _discovery_role(url,title):
    from wi_article_search import normalize_result
    return (normalize_result({'url':url,'title':title}) or {}).get('record_type')


def _offline_provenances(rows,versions):
    # Local immutable response files can have slow first-open latency on Windows.
    # Bound concurrency and still run every existing provenance/hash check; this
    # performs no HTTP requests and does not trust stored success flags.
    candidates=[row for row in rows if _doc(row)[0].get('acquisition_method')=='public_snapshot_reparse']
    if len(candidates)<2:return {row['id']:validate_offline_source_response(row,versions) for row in candidates}
    with ThreadPoolExecutor(max_workers=8,thread_name_prefix='wi-archive-proof') as pool:
        proofs=pool.map(lambda row:validate_offline_source_response(row,versions),candidates)
        return {row['id']:proof for row,proof in zip(candidates,proofs)}


def _collect(data,*,trust_stored_status=False,include_excluded=False):
    records={};article_ids={r['id']:r for r in data.get('articles',[]) if not r.get('duplicate_of')}
    current_eligibility_policy=eligibility_policy_version()
    provenance_started=perf_counter()
    provenances=_offline_provenances(article_ids.values(),data.get('source_versions',[]))
    timings=_READ_TIMINGS.get()
    if timings is not None:timings['archive_provenance_seconds']=perf_counter()-provenance_started
    reviewed=defaultdict(list)
    for review in data.get('eligibility_reviews',[]):reviewed[review['article_id']].append(review)
    exclusions={};resources={}
    aliases={url_key(r.get('url','')):url_key(article_ids[r['duplicate_of']].get('url',''))
             for r in data.get('articles',[]) if r.get('duplicate_of') in article_ids and url_key(r.get('url',''))}
    def put(row,origin):
        doc,meta=_doc(row);url=row.get('url') or doc.get('url','');title=row.get('title') or doc.get('title','')
        key=wechat_link_key(url) or url_key(url) or 'provider-id:'+str(meta.get('review_id') or meta.get('weread_review_id'))
        key=aliases.get(key,key)
        if row.get('article_id') in article_ids:key=url_key(article_ids[row['article_id']]['url']) or key
        provenance=(provenances[row['id']] if row['id'] in provenances else validate_offline_source_response(row,data.get('source_versions',[]))) if origin=='articles' else None
        quality=assess_article(row,trust_stored_status=trust_stored_status,source_response_provenance=provenance)
        eligibility=None
        if origin=='articles':
            document_hash=digest(doc) if reviewed[row['id']] else None
            matching=[review for review in reviewed[row['id']] if review['article_version']==row.get('version') and review['document_hash']==document_hash
                      and review.get('reviewer_version')==current_eligibility_policy]
            eligibility=max(matching,key=lambda review:(str(review.get('reviewed_at') or ''),str(review.get('id') or ''))) if matching else evaluate_eligibility(row)
            if eligibility.get('article_eligible') is True and matching:
                original=str(doc.get('markdown') or '')+'\n'+'\n'.join(str(p.get('text') or '') for p in doc.get('paragraphs',[]))
                quotes=eligibility.get('evidence_quotes') or []
                if not quotes or any(not isinstance(quote,str) or quote not in original for quote in quotes):
                    eligibility=evaluate_eligibility(row)
        observed={'url':url,'title':title,'published_at':row.get('published_at') or doc.get('published_at'),
                  'source_kind':row.get('source_kind') or doc.get('source_kind','unknown'),'article_id':row.get('id') if origin=='articles' else row.get('article_id'),
                  'account_hint':row.get('account_name_hint') or row.get('publisher') or doc.get('publisher',''),
                  'origin':origin,'quality':quality,'eligibility':eligibility}
        if eligibility and eligibility.get('article_eligible') is False:exclusions[key]=observed
        role=meta.get('record_type')
        if url:
            # Interpret already saved discoveries with the same current public
            # classifier. A wiki/profile/PDF URL is not a published article
            # merely because an earlier parser stored it as a generic lead.
            from wi_article_search import normalize_result
            role=_discovery_role(url,title) or role or 'UNCLASSIFIED_PAGE'
        structure=doc.get('integrity_checks',{}) or {}
        role_article=eligibility and eligibility.get('article_eligible') is True
        article_structure=structure.get('body_locator')=='article_container' or structure.get('main_is_article') is True
        body_evidence=origin=='articles' and bool(eligibility and eligibility.get('article_eligible') is not False) and bool(
            quality['source_response_provenance_verified'] and doc.get('paragraphs') and structure.get('not_directory_page',True)
            and (role_article or article_structure))
        promoted=body_evidence and (role!='DISCOVERY_PAGE' or role_article)
        if role=='DOCUMENT_LINK':
            recovery=meta.get('embedded_document_recovery',{}) or {}
            publication_link=recovery.get('parent_url')
            publication=normalize_result({'url':publication_link}) if publication_link else None
            associated=bool(publication and publication['record_type']=='ARTICLE_LEAD'
                and url_key(publication_link)!=url_key(url) and re.fullmatch(r'[a-f0-9]{64}',str(recovery.get('parent_response_sha256') or ''))
                and recovery.get('request_sent') is True and recovery.get('http_status')==200)
            # A direct PDF is a research document until an actual publication
            # association is established. A paper merely mentioning reports
            # or announcements cannot promote a stand-alone research file.
            promoted=origin=='articles' and quality['text_complete'] and quality['source_response_provenance_verified'] and associated
        unproven_resource=role in ('DISCOVERY_PAGE','DOCUMENT_LINK','UNCLASSIFIED_PAGE') and not promoted
        basic_eligible=_eligible(url,title,meta,body_evidence=promoted)
        if unproven_resource:
            resources.setdefault(key,{'key':key,'record_type':role,'documents':[]})['documents'].append(observed)
        if not basic_eligible or unproven_resource:return
        bucket=records.setdefault(key,{'key':key,'documents':[]});bucket['documents'].append(observed)
    for row in article_ids.values():put(row,'articles')
    for row in data.get('directory',[]):
        if row.get('article_id') in article_ids:continue
        meta={**row.get('raw_metadata',{}),'review_id':row.get('review_id','')}
        put({**row,'metadata':meta,'integrity_status':row.get('content_status','TITLE_ONLY'),
             'source_kind':'official' if row.get('acquisition_channel') in ('official_snapshot','public_url') or meta.get('source_kind')=='official' else 'wechat',
             'summary':meta.get('summary','')},'directory')
    for row in data.get('leads',[]):
        put({**row,'integrity_status':'PARTIAL_CONTENT' if row.get('snippet') else 'TITLE_ONLY'},'search')
    families={}
    for record in records.values():
        if record['key'] in exclusions:continue
        reprints=[d['quality']['original_wechat_url'] for d in record['documents'] if d['quality']['content_relation']=='EXPLICIT_WECHAT_REPRINT']
        family=reprints[0] if len(set(reprints))==1 else record['key']
        bucket=families.setdefault(family,{'key':family,'documents':[]});bucket['documents']+=record['documents']
    result=list(families.values())
    material_leads=[value for key,value in resources.items() if key not in records and key not in exclusions]
    return {'records':result,'excluded':list(exclusions.values()),'material_leads':material_leads} if include_excluded else result


def _saved_original_links(data):
    """Metadata preservation is independent of title, body or account identity."""
    links={}
    for source,rows in [('articles',data.get('articles',[])),('directory',data.get('directory',[])),('search',data.get('leads',[]))]:
        for row in rows:
            doc,meta=_doc(row)
            candidates=[('url',row.get('url') or doc.get('url')),
                ('original_wechat_url',row.get('original_wechat_url') or meta.get('original_wechat_url')),
                ('original_url',doc.get('original_url'))]
            for field,url in candidates:
                normalized=wechat_link_key(url)
                if not normalized:continue
                record=links.setdefault(normalized,{'url':normalized,'title':row.get('title') or doc.get('title') or '',
                                                   'account_attribution_status':'PENDING','observations':[]})
                record['observations'].append({'table':source,'id':row.get('id'),'field':field,'stored_url':url})
                if meta.get('account_identity_verified') is True:record['account_attribution_status']='VERIFIED'
    return sorted(links.values(),key=lambda row:row['url'])


def summarize(data,*,window_start='2025-01-01T00:00:00+08:00',window_end=None,trust_stored_status=False):
    end=_date(window_end) or _date(data.get('observed_at')) or datetime.now(BJ);start=_date(window_start)
    collection=_collect(data,trust_stored_status=trust_stored_status,include_excluded=True);records=collection['records']
    month_rows=[];cursor=start.replace(day=1,hour=0,minute=0,second=0,microsecond=0)
    while cursor<end:
        month_rows.append({'month':cursor.strftime('%Y-%m'),'discovered':0,'text_complete':0,'level1':0,'level2':0,'original_wechat_links':0})
        cursor=cursor.replace(year=cursor.year+(cursor.month==12),month=cursor.month%12+1)
    month_map={r['month']:r for r in month_rows};levels=Counter();source_kinds=Counter();complete_sources=Counter();published_unknown=0;outside=0;in_window=0
    text=0;structural_text=0;unknown_role_text=0;original_links=set();live_accounts=set();archive_accounts=set();confirmed_accounts=set();samples=[]
    saved_originals=_saved_original_links(data)
    for record in records:
        docs=record['documents']
        admitted=lambda d:bool(d['quality']['text_complete'] and (d.get('eligibility') or {}).get('article_eligible') is True)
        best=min(docs,key=lambda d:(not admitted(d),not d['quality']['text_complete'],d['quality']['quality_level']))
        complete=any(admitted(d) for d in docs)
        structural=any(d['quality']['text_complete'] for d in docs)
        structural_text+=structural;unknown_role_text+=bool(structural and not complete)
        level=min(d['quality']['quality_level'] if admitted(d) else max(3,d['quality']['quality_level']) for d in docs)
        text+=complete;levels['L'+str(level)]+=1;source_kinds[best['source_kind']]+=1
        if complete:complete_sources[best['source_kind']]+=1
        originals={wechat_link_key(d['url']) for d in docs if is_wechat_url(d['url'])}
        originals.update(d['quality']['original_wechat_url'] for d in docs if d['quality']['original_wechat_url'])
        original_links.update(originals)
        for d in docs:
            q=d['quality'];account=q['account_key']
            if admitted(d) and account:
                if q['live_wechat_response']:live_accounts.add(account)
                elif d['source_kind']=='manual':archive_accounts.add(account)
                if q['account_attribution_status']=='VERIFIED':confirmed_accounts.add(account)
        original_dates={_date(d['published_at']) for d in docs if is_wechat_url(d['url']) and _date(d['published_at'])}
        dates=original_dates or {_date(d['published_at']) for d in docs if _date(d['published_at'])}
        months={v.astimezone(BJ).strftime('%Y-%m') for v in dates}
        published=next(iter(dates)) if len(months)==1 else None
        if not published:published_unknown+=1
        elif not start<=published<end:outside+=1
        else:
            in_window+=1;m=month_map[published.astimezone(BJ).strftime('%Y-%m')]
            m['discovered']+=1;m['text_complete']+=complete;m['level1']+=level==1;m['level2']+=level==2;m['original_wechat_links']+=bool(originals)
        if originals:samples.append({'title':best['title'],'original_wechat_urls':sorted(originals),'available_urls':sorted({d['url'] for d in docs if d['url']}),
                                    'quality_level':level,'text_complete':complete,'source_kind':best['source_kind'],
                                    'published_at':published.isoformat() if published else None,
                                    'publication_basis':'original_wechat_document' if original_dates else 'available_source_publication_not_original_wechat_date',
                                    'account_attribution':'VERIFIED' if any(d['quality']['account_attribution_status']=='VERIFIED' for d in docs) else 'PENDING'})
    entities=[r for r in data.get('verified_entities',[]) if r.get('review_status')=='AGENT_VERIFIED' and r.get('entity_type')=='Company']
    ai=[r for r in entities if isinstance(r.get('trusted_fields',{}).get('ai_relevance'),dict) and r['trusted_fields']['ai_relevance'].get('ai_related')=='YES']
    funding={r['event_fingerprint'] for r in data.get('verified_funding',[]) if r.get('status')=='VERIFIED' and r.get('verified_entity_id') and r.get('event_fingerprint')}
    failed=[r for r in data.get('jobs',[]) if r.get('status') in ('failed','blocked','auth_required','quota_exhausted','rate_limited','needs_login')]
    return {'policy_version':VERSION,'collection_policy_version':METRICS_VERSION,
        'eligibility_policy_version':eligibility_policy_version(),'observed_at':data.get('observed_at') or end.isoformat(),
        'window_start':start.isoformat(),'window_end':end.isoformat(),
        'metrics':{'discovered_articles':len(records),'full_text_available':text,'full_text_rate':text/len(records) if records else None,
                   'structurally_readable_body_articles':structural_text,'body_role_pending_articles':unknown_role_text,
                   'original_wechat_links_saved':len(saved_originals),'original_wechat_links_in_eligible_articles':len(original_links),
                   'live_wechat_accounts_with_text':len(live_accounts),
                   'archived_wechat_accounts_with_text':len(archive_accounts),'text_account_attribution_verified':len(confirmed_accounts),
                   'verified_ai_companies':len({r['id'] for r in ai}) if 'verified_entities' in data else None,
                   'identity_verified_companies':len({r['id'] for r in entities}) if 'verified_entities' in data else None,
                   'fully_verified_funding_events':len(funding) if 'verified_funding' in data else None,
                   'body_gaps':len(records)-text,'failed_or_blocked_tasks':len(failed),
                   'known_date_in_window':in_window,'publication_date_unknown_or_conflicting':published_unknown,'outside_window':outside,
                   'in_window_full_text_available':sum(m['text_complete'] for m in month_rows),
                   'excluded_non_article_materials':len(collection['excluded']),
                   'excluded_materials_with_complete_text':sum(d['quality']['text_complete'] for d in collection['excluded']),
                   'discovery_material_leads':len(collection['material_leads']),
                   'unclassified_page_leads':sum(r['record_type']=='UNCLASSIFIED_PAGE' for r in collection['material_leads']),
                   'research_documents_with_complete_text':sum(r['record_type']=='DOCUMENT_LINK' and any(d['quality']['text_complete'] for d in r['documents']) for r in collection['material_leads']),
                   'raw_article_rows':len(data.get('articles',[])),'unique_library_articles':sum(not r.get('duplicate_of') for r in data.get('articles',[]))},
        'levels':{key:levels[key] for key in ('L1','L2','L3','L4')},'best_available_source_kinds':dict(source_kinds),
        'full_text_best_available_source_kinds':dict(complete_sources),'months':month_rows,'wechat_link_samples':samples,
        'excluded_research_materials':collection['excluded'],
        'discovery_material_leads':collection['material_leads'],
        'discovery_material_types':dict(Counter(r['record_type'] for r in collection['material_leads'])),
        'saved_original_wechat_links':saved_originals,
        'failure_distribution':dict(Counter(r.get('blocked_state') or r.get('status') for r in failed)),
        'definitions':{'discovered_articles':'已知具有单篇文章链接形态或实际文章结构/正文角色证据的去重记录，包括窗口外、日期未知和标题线索；明确转载与微信原文同属一篇；目录、未分类页和未证明文章关联的独立文档另列，不是2025年至今全量发表总数或已验证公众号文章总数',
          'full_text_available':'已入库、文字完整且允许本地保存，并有当前正文版本/哈希绑定的明确文章角色确认（或当前确定性文章角色规则确认）；UNKNOWN不得计完整正文。包括官网独立文章与合法归档，不等于公众号整篇核实或事实核验',
          'structurally_readable_body_articles':'旧完整文字统计口径：文字结构完整且可保存，仍可能缺文章角色确认；为口径对照保留，不能当严格可用正文',
          'body_role_pending_articles':'结构完整但尚无明确文章角色确认的文章线索；不计full_text_available，保留原记录待审，不代表删除',
          'original_wechat_links_saved':'全部原始文章/目录/搜索线索/明确原始出处中合法语法的mp链接去重；标题未知和归属待核也保留，不表示原文可读、发表存在已复验或账号已唯一核实；拼接瑕疵排除',
          'discovery_material_leads':'目录、文档入口及未分类页面单独按链接去重；未取得可验证文章证据时不进入文章和正文分母；HTML须实际文章结构或正文角色证据，直达PDF须真实文章发布页响应和内容哈希关联方可晋升；完整研究文档另列',
          'live_wechat_accounts_with_text':'实际取得公众号正文后观察到的公开biz/授权目录标识去重；不计搜索账号提示或官网同步，不代表全部身份已核实',
          'verified_ai_companies':'企业身份及AI业务字段均经独立证据核实；AI UNKNOWN不计',
          'months':'仅真实发布时间可归月；原微信日期优先，只有转载时按实际转载发布时间归月并另标，不能作为原微信公众号发布月证明；不以搜索范围、采集日期或URL日期补时间；冲突/未知单列',
          'quality_levels':'L1原始公众号整篇结构及已知媒体核验；L2完整合法公开转载且明确原始出处；L3部分/摘要/独立报道；L4仅标题日期链接'}}


def load_snapshot():
    with db.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        at=conn.execute('SELECT clock_timestamp() at').fetchone()['at']
        names={r['tablename'] for r in conn.execute('SELECT tablename FROM pg_tables WHERE schemaname=%s',(db.SCHEMA,))}
        data={'observed_at':at.isoformat()}
        data['articles']=conn.execute('SELECT * FROM articles').fetchall()
        data['source_versions']=_load_source_versions(data['articles'],conn)
        for key,table in [('directory','directory_articles'),('leads','article_leads'),('verified_entities','verified_entities'),('verified_funding','verified_funding_events'),('attempts','article_acquisition_observations'),('eligibility_reviews','article_eligibility_reviews')]:
            data[key]=conn.execute('SELECT * FROM '+table).fetchall() if table in names else []
        data['jobs']=conn.execute('SELECT id,kind,status,blocked_state,channel_id,error,network_attempts FROM jobs').fetchall()
    return data


_READ_TIMINGS=ContextVar('wi_article_quality_read_timings',default=None)
_OVERVIEW_TTL_SECONDS=15.0
_OVERVIEW_LOCK=RLock()
_OVERVIEW_CACHE=None


def overview(*,force_refresh=False):
    """Complete metrics from a timestamped read-only snapshot, reused for 15s.

    The TTL starts after computation; observed_at is the original database
    cutoff, not the cache-hit time. Expiry rereads the database and rechecks
    local archive stat/hash evidence. Audits may explicitly force a refresh;
    summarize/load_snapshot and exports retain their uncached behavior.
    """
    global _OVERVIEW_CACHE
    # One producer per process: a cancelled browser request must not cause the
    # next menu click to launch another simultaneous full-snapshot computation.
    with _OVERVIEW_LOCK:
        key=(db.SCHEMA,db._dsn,str(db.ROOT),VERSION,METRICS_VERSION)
        if force_refresh or _OVERVIEW_CACHE is None or _OVERVIEW_CACHE[0]!=key or monotonic()>=_OVERVIEW_CACHE[1]:
            timings={};token=_READ_TIMINGS.set(timings)
            try:
                started=perf_counter();thread_started=thread_time();process_started=process_time()
                snapshot=load_snapshot()
                timings.update(load_snapshot_seconds=perf_counter()-started,
                    load_snapshot_thread_cpu_seconds=thread_time()-thread_started,
                    load_snapshot_process_cpu_seconds=process_time()-process_started)
                started=perf_counter();thread_started=thread_time();process_started=process_time()
                result=summarize(snapshot)
                timings.update(summarize_seconds=perf_counter()-started,
                    summarize_thread_cpu_seconds=thread_time()-thread_started,
                    summarize_process_cpu_seconds=process_time()-process_started)
            finally:_READ_TIMINGS.reset(token)
            result['ready']=True
            computed=datetime.now(BJ)
            result['snapshot_cache']={'policy':'SHORT_LIVED_READ_ONLY_SNAPSHOT','ttl_seconds':_OVERVIEW_TTL_SECONDS,
                'snapshot_at':result['observed_at'],'computed_at':computed.isoformat(),
                'expires_at':(computed+timedelta(seconds=_OVERVIEW_TTL_SECONDS)).isoformat(),
                'ttl_basis':'AFTER_COMPUTATION','refresh_on_expiry':True,'computation_seconds':timings,
                'metrics_runtime_version':METRICS_RUNTIME_VERSION,
                'runtime':{'python_version':sys.version.split()[0],'executable':sys.executable,
                    'source_file':str(Path(__file__).resolve()),'source_sha256':_RUNTIME_SOURCE_SHA256,
                    'trace_active':sys.gettrace() is not None,'profile_active':sys.getprofile() is not None,
                    'credit_cache_entries':len(_CREDIT_CACHE),'wechat_cache':_wechat_link_key.cache_info()._asdict()},
                'contract':'最多复用计算完成后15秒的同一只读快照；observed_at是数据库快照时间。到期重新读取数据并检查归档证据；不返回过期快照作为失败兜底。'}
            _OVERVIEW_CACHE=(key,monotonic()+_OVERVIEW_TTL_SECONDS,result)
        # Callers may add page fields without mutating the shared cached proof.
        return deepcopy(_OVERVIEW_CACHE[2])


def export_snapshot(output_dir,baseline_path=None):
    folder=Path(output_dir).resolve();folder.mkdir(parents=True,exist_ok=True)
    current=load_snapshot();after=summarize(current)
    before=None
    if baseline_path:
        raw=json.loads(Path(baseline_path).read_text('utf-8'));ids=[row['id'] for row in raw['articles']]
        versions={(v['article_id'],v['version']):v for v in db.rows('SELECT article_id,version,content_hash,document FROM article_versions WHERE article_id=ANY(%s)',(ids,))}
        resolved=0
        for row in raw['articles']:
            version=versions.get((row['id'],row['version']))
            if version and version['content_hash']==row.get('content_hash'):
                row['document']=version['document'];resolved+=1
        raw['source_versions']=list(versions.values())
        before=summarize(raw,window_end=raw['observed_at'],trust_stored_status=resolved<len(raw['articles']))
        before['legacy_baseline_stats']=raw.get('stats',{})
        before['immutable_baseline_document_resolution']={'resolved':resolved,'total':len(raw['articles']),
                'basis':'article_versions exact id/version/content_hash; same current eligibility rules for before/after'}
    target=folder/('article-growth-'+datetime.now(BJ).strftime('%Y%m%d-%H%M%S%f')+'.json')
    if target.exists():raise FileExistsError(target)
    result={'before':before,'after':after,'articles':_collect(current),'body_attempts':current['attempts'],'raw_rows_modified':0,'network_requests':0}
    target.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),'utf-8')
    import csv
    months=target.with_name(target.stem+'-months.csv');old_months={m['month']:m for m in (before or {}).get('months',[])}
    columns=('month','before_discovered','after_discovered','before_text_complete','after_text_complete','before_original_wechat_links','after_original_wechat_links','after_level1','after_level2')
    with months.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=columns);writer.writeheader()
        for m in after['months']:
            old=old_months.get(m['month'],{})
            writer.writerow({'month':m['month'],'before_discovered':old.get('discovered'),'after_discovered':m['discovered'],
                'before_text_complete':old.get('text_complete'),'after_text_complete':m['text_complete'],
                'before_original_wechat_links':old.get('original_wechat_links'),'after_original_wechat_links':m['original_wechat_links'],
                'after_level1':m['level1'],'after_level2':m['level2']})
    report=target.with_name(target.stem+'-report.md')
    old=(before or {}).get('metrics',{});new=after['metrics'];display=lambda value:'未在基线快照' if value is None else str(value)
    lines=['# 真实文章与正文增长快照','',f'实际快照：{after["observed_at"]}；质量规则：{VERSION}；文章统计规则：{METRICS_VERSION}；正文角色规则：{eligibility_policy_version()}。',
           '', '| 指标 | 修复前 | 当前 |','| --- | ---: | ---: |']
    names={'discovered_articles':'全部已知去重单篇线索','unique_library_articles':'唯一文章库记录','full_text_available':'可合法使用完整文字（所有来源）',
           'original_wechat_links_saved':'已保存微信原始链接','live_wechat_accounts_with_text':'取得原站文字的公众号公开标识',
           'archived_wechat_accounts_with_text':'归档文字涉及公众号标识','known_date_in_window':'新窗口内真实发布时间已知',
           'in_window_full_text_available':'新窗口内已知日期且文字完整','publication_date_unknown_or_conflicting':'发布时间未知或冲突',
           'outside_window':'窗口外资料','verified_ai_companies':'身份与AI业务均核实企业','fully_verified_funding_events':'全部必需字段均核实融资事件','body_gaps':'待补正文线索',
           'excluded_non_article_materials':'有原文证据的非文章资料（留库不计文章）',
           'excluded_materials_with_complete_text':'非文章资料中的完整文字（不计正文成果）',
           'discovery_material_leads':'目录/文档入口/未分类页面资料线索（不计文章）',
           'unclassified_page_leads':'其中未分类页面线索',
           'research_documents_with_complete_text':'完整研究文档（不计文章正文）'}
    for key,name in names.items():lines.append(f'| {name} | {display(old.get(key))} | {display(new.get(key))} |')
    lines+=['',f'此前内容分级：{json.dumps((before or {}).get("levels"),ensure_ascii=False)}；当前内容分级：{json.dumps(after["levels"],ensure_ascii=False)}。',
            f'完整文字按最佳可用来源分列：此前 {json.dumps((before or {}).get("full_text_best_available_source_kinds"),ensure_ascii=False)}；当前 {json.dumps(after["full_text_best_available_source_kinds"],ensure_ascii=False)}。',
            '', '全文获取比例以全部已知单篇线索为分母，包括窗口外及日期未知项，不是账号发表总量或历史召回率。',
            'L1公众号原站整篇、L2明确来源完整转载、L3部分/摘要/独立报道、L4仅标题日期链接分别保存。官网原创不作公众号转载。',
            '月份只使用已知真实发布时间；原微信公众号日期优先，仅有转载时使用实际转载日期并另标，不证明原公众号发表月。',
            '原始数据未因导出修改，全部检索、正文访问与失败日志另列；本地分级、导出或任务入队不构成新增文章。',
            '',f'逐条等级、原链接与失败观察：[{target.name}]({target.name})；2025–2026逐月对照：[{months.name}]({months.name})。']
    if before:
        resolution=before['immutable_baseline_document_resolution'];legacy=before['legacy_baseline_stats'].get('text_complete')
        lines+=['',f'历史界面原口径完整文字 {display(legacy)} 条；修复前表格按本次相同文章适用性与合法全文规则重算。基线正文来自不可变 article_versions，逐条 ID / 版本 / 内容哈希完全匹配 {resolution["resolved"]} / {resolution["total"]}；未匹配项只能使用原保存状态，不能宣称已重新获取。']
    report.write_text('\n'.join(lines),'utf-8')
    return {'path':str(target),'monthly_csv':str(months),'report':str(report),'before':before['metrics'] if before else None,'after':after['metrics'],
            'sha256':hashlib.sha256(target.read_bytes()).hexdigest()}


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('mode',choices=['backfill','overview','export'])
    parser.add_argument('--output',type=Path);parser.add_argument('--baseline',type=Path);args=parser.parse_args()
    if args.mode=='export':result=export_snapshot(args.output or db.ROOT/'deliveries'/'article-growth',args.baseline)
    else:
        from time import perf_counter
        started=perf_counter();result=backfill_article_quality() if args.mode=='backfill' else overview()
        result['elapsed_seconds']=round(perf_counter()-started,3)
        if args.output:
            if args.output.exists():raise FileExistsError('既有观察记录保留：'+str(args.output))
            args.output.parent.mkdir(parents=True,exist_ok=True)
            args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),'utf-8')
    print(json.dumps(result,ensure_ascii=False,default=str))
