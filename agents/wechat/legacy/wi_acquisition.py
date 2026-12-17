"""Independent, public-only article providers and conservative completeness checks.

Requests use no account cookies and never follow redirects to non-public hosts.
The actual TCP target is pinned to a validated public address; TLS still verifies
the original hostname. Imported documents are parsed locally, without uploads.
"""
from __future__ import annotations

import hashlib
import ipaddress
import io
import re
import socket
import time
import json
import uuid
import threading
import codecs
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol
from urllib.parse import parse_qs, parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree as ET

import httpx
from bs4 import BeautifulSoup, NavigableString, Comment

USER_AGENT = 'WeChatInvestmentIntelligence/1.0 (+public-article-research)'
MAX_BYTES = 12 * 1024 * 1024
PUBLIC_RESPONSE_ROOT = Path(__file__).resolve().parent/'runtime'/'public-responses'
PUBLIC_PACING_ROOT = Path(__file__).resolve().parent/'runtime'/'public-pacing'
PUBLIC_ROBOTS_ROOT = Path(__file__).resolve().parent/'runtime'/'public-robots'
PUBLIC_MIN_INTERVAL = 2.0
PUBLIC_MAX_PACING_WAIT = 5.0
_PACING_LOCKS = {}
_PACING_LOCKS_GUARD = threading.Lock()
ALLOWED_STATUSES = ('FULL_VERIFIED', 'TEXT_COMPLETE_ASSETS_PARTIAL', 'PARTIAL_CONTENT',
                    'TITLE_ONLY', 'ACCESS_RESTRICTED', 'PARSE_FAILED')
RESTRICTION = re.compile(r'环境异常|访问过于频繁|完成验证后|请完成验证|请在微信客户端打开|该内容已被发布者删除|此内容因违规|账号已迁移|captcha|access denied|verify you are human|enable javascript and cookies', re.I)
TRUNCATION = re.compile(r'展开剩余全文|登录后阅读全文|付费后阅读全文|订阅后阅读全文|内容加载失败|正文加载中|read the full article by subscribing', re.I)
_ROBOTS: dict[str, tuple[float, RobotFileParser | None]] = {}


def is_directory_url(url):
    parsed=urlsplit(url);path=parsed.path.lower();host=(parsed.hostname or '').lower().removeprefix('www.')
    if host=='microsoft.com' and re.search(r'/research/(?:lab|people|person|group|research-area|project|publication|video|quarterly-brief|theme|product|collaboration)(?:/|$)',path):return True
    if host=='hai.stanford.edu' and re.search(r'^/(?:research/)?(?:fellowship-programs|grant-programs|become-hai-affiliated-faculty)(?:/|$)',path):return True
    return bool(re.search(r'/(?:category|categories|tags?|archives?|authors?|topics?|pages?(?:[-_]?\d+)?|subscribe|subscription)(?:/|$)',path)
        or re.search(r'/(?:articles?|posts?|news|newsroom|research|research-reports|blogs?|stories|insights?|perspectives|ideas|press|podcasts|publications|newsletter)/?$',path))


class AcquisitionError(RuntimeError):
    pass


class AccessRestricted(AcquisitionError):
    pass


class DiscoveryUnavailable(AcquisitionError):
    pass


def _response_error(response,restricted=False):
    error=(AccessRestricted if restricted else AcquisitionError)(
        '公开入口返回 HTTP %s；未绕过访问限制' % response.status_code)
    error.status_code=response.status_code
    error.content_type=response.headers.get('content-type','')[:150]
    error.retry_after=response.headers.get('retry-after','')[:150]
    return error


class WeChatArticleProvider(Protocol):
    name: str
    def acquire(self, url: str, store_content: bool = True) -> dict: ...


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def canonical_url(url: str) -> str:
    """Normalize identity without dropping article identifiers or fetching DNS."""
    p = urlsplit(url.strip())
    if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password:
        raise AcquisitionError('文章链接格式无效')
    tracking = {'from', 'isappinstalled', 'scene', 'subscene', 'clicktime', 'enterid', 'sessionid',
                'exportkey', 'pass_ticket', 'wx_header', 'chksm', 'ascene', 'mpshare', 'srcid',
                'sharer_shareinfo', 'sharer_shareinfo_first', 'spm', 'fbclid', 'gclid'}
    pairs = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
             if not k.lower().startswith('utm_') and k.lower() not in tracking]
    if p.hostname == 'mp.weixin.qq.com' and p.path == '/s':
        pairs = [(k, v) for k, v in pairs if k in ('__biz', 'mid', 'idx', 'sn')]
    hostname = p.hostname.lower()
    authority = '[' + hostname + ']' if ':' in hostname else hostname
    if p.port and (p.scheme, p.port) not in (('https', 443), ('http', 80)):
        authority += ':' + str(p.port)
    return urlunsplit((p.scheme.lower(), authority, p.path or '/', urlencode(sorted(pairs)), ''))


def safe_url(url: str) -> str:
    """Validate syntax and every DNS answer, before any network request."""
    if not isinstance(url, str) or len(url) > 8192 or any(ord(c) < 32 for c in url):
        raise AcquisitionError('文章链接格式无效')
    p = urlsplit(url.strip())
    try:
        port = p.port
    except ValueError as exc:
        raise AcquisitionError('文章链接端口无效') from exc
    if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password or port not in (None, 80, 443):
        raise AcquisitionError('仅支持不含凭据的公开 HTTP(S) 链接与标准端口')
    hostname = p.hostname.encode('idna').decode('ascii')
    if hostname == 'localhost' or hostname.endswith(('.local', '.localhost', '.internal')):
        raise AcquisitionError('禁止访问本机或内网地址')
    try:
        addresses = socket.getaddrinfo(hostname, port or (443 if p.scheme == 'https' else 80), type=socket.SOCK_STREAM)
    except OSError as exc:
        raise AcquisitionError('公开来源 DNS 查询失败；请检查运行环境联网权限') from exc
    if not addresses or any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):
        raise AcquisitionError('禁止访问非公开网络地址')
    authority = hostname if ':' not in hostname else '[' + hostname + ']'
    if port:
        authority += ':' + str(port)
    return urlunsplit((p.scheme, authority, p.path or '/', p.query, ''))


def _pinned_target(url: str):
    url = safe_url(url)
    p = urlsplit(url)
    # Repeat the resolution and validate the address used for this exact socket.
    addresses = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == 'https' else 80), type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):
        raise AcquisitionError('DNS 解析结果包含非公开地址')
    address = addresses[0][4][0]
    authority = '[' + address + ']' if ':' in address else address
    if p.port:
        authority += ':' + str(p.port)
    return url, urlunsplit((p.scheme, authority, p.path, p.query, '')), p.netloc, p.hostname


def _robots_interval(url):
    """Use the permitted crawler's cached policy; never fetch another URL here."""
    p=urlsplit(url);origin=urlunsplit((p.scheme,p.netloc,'','',''))
    parser=(_ROBOTS.get(origin) or (None,None))[1]
    if parser is None:return 0.0
    delay=parser.crawl_delay(USER_AGENT)
    if delay is None:delay=parser.crawl_delay('*')
    interval=float(delay) if isinstance(delay,(int,float)) and delay>=0 else 0.0
    rate=parser.request_rate(USER_AGENT) or parser.request_rate('*')
    if rate and rate.requests>0:interval=max(interval,rate.seconds/rate.requests)
    return interval


def _pacing_deferred(url,due,reason):
    """Local scheduling deferral, never a fabricated server 429/Retry-After."""
    import wi_channels as channels
    host=urlsplit(url).hostname or ''
    channel='public_wechat' if host=='mp.weixin.qq.com' else 'official_articles'
    jid=channels.CURRENT_JOB.get()
    if jid:
        import wi_db as db
        job=db.one('SELECT channel_id,kind,payload FROM jobs WHERE id=%s',(jid,))
        if job:channel=job.get('channel_id') or channels.channel_for_job(job)
    deadline=datetime.fromtimestamp(due,timezone.utc)
    error=channels.ChannelBlocked(channel,'RATE_LIMITED','LOCAL_PACING：'+reason,deadline,
        '到达本地每域请求间隔/robots crawl_delay时刻后按原断点再领取；不是上游429或Retry-After',host,
        admission_blocked=True)
    error.limiter_origin='LOCAL_PACING';error.actual_request_sent=False;error.http_status=None
    error.diagnostic={'limiter_origin':'LOCAL_PACING','actual_request_sent':False,'http_status':None,
                      'request_scope':'current_url','requested_url':public_receipt_url(url),
                      'retry_at':deadline.isoformat(),'host':host,'reason':reason}
    raise error


def _try_pacing_file_lock(handle):
    handle.seek(0)
    try:
        if __import__('os').name=='nt':
            import msvcrt
            msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        return True
    except (OSError,BlockingIOError):return False


def _release_pacing_file_lock(handle):
    handle.seek(0)
    if __import__('os').name=='nt':
        import msvcrt
        msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(),fcntl.LOCK_UN)


def _write_pacing_state(path,payload):
    temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    temporary.write_text(json.dumps(payload,ensure_ascii=False),encoding='utf-8')
    temporary.replace(path)


@contextmanager
def _public_request_slot(url,*,state_root=None,clock=None,sleeper=None,minimum_interval=None,crawl_delay=None,max_wait=None):
    """Serialize each hostname across threads/processes, including robots GETs.

    The file lock spans one HTTP operation. Completion time is atomically
    persisted, so a restart/second worker observes the same minimum delay.
    Long waits return a host-scoped queue deferral instead of blocking a worker.
    Optional clock/storage injection is used only by offline tests.
    """
    clock=clock or time.time;sleeper=sleeper or time.sleep
    interval=max(PUBLIC_MIN_INTERVAL if minimum_interval is None else minimum_interval,
                 _robots_interval(url) if crawl_delay is None else crawl_delay)
    interval=max(0.0,float(interval));wait_cap=PUBLIC_MAX_PACING_WAIT if max_wait is None else max_wait
    host=(urlsplit(url).hostname or '').lower()
    if not host:raise AcquisitionError('公开请求频控缺少合法域名')
    root=Path(state_root) if state_root is not None else PUBLIC_PACING_ROOT
    root.mkdir(parents=True,exist_ok=True);key=hashlib.sha256(host.encode()).hexdigest()
    state_path=root/(key+'.json');lock_path=root/(key+'.lock')
    with _PACING_LOCKS_GUARD:lock=_PACING_LOCKS.setdefault(host,threading.Lock())
    started=clock();deadline=started+float(wait_cap)
    while not lock.acquire(blocking=False):
        if clock()>=deadline:_pacing_deferred(url,clock()+max(interval,0.1),'该域名有另一个进行中的公开请求')
        sleeper(0.05)
    handle=None;file_locked=False
    try:
        handle=lock_path.open('a+b')
        handle.seek(0,2)
        if handle.tell()==0:handle.write(b'0');handle.flush()
        while not _try_pacing_file_lock(handle):
            if clock()>=deadline:_pacing_deferred(url,clock()+max(interval,0.1),'该域名由另一个后台进程进行请求')
            sleeper(0.05)
        file_locked=True
        try:state=json.loads(state_path.read_text('utf-8')) if state_path.exists() else {}
        except (OSError,ValueError):
            # Fail closed for at least one interval; a corrupt state must not
            # silently allow an immediate request or an unbounded busy loop.
            state={'last_completed_at':clock(),'state_recovered_at':clock()}
            _write_pacing_state(state_path,state)
        last=state.get('last_completed_at')
        due=float(last)+interval if isinstance(last,(int,float)) else clock()
        wait=max(0.0,due-clock())
        if wait>max(0.0,deadline-clock()):_pacing_deferred(url,due,'等待该域名最小间隔或robots crawl_delay，释放worker处理其他域名')
        if wait:sleeper(wait)
        request_started=clock()
        try:yield {'host':host,'started_at':request_started,'minimum_interval':interval}
        finally:
            payload={'host':host,'last_started_at':request_started,'last_completed_at':clock(),
                     'minimum_interval':interval,'limiter_origin':'LOCAL_PACING'}
            _write_pacing_state(state_path,payload)
    finally:
        if handle is not None:
            if file_locked:_release_pacing_file_lock(handle)
            handle.close()
        lock.release()


def decode_public_text(data: bytes, content_type: str = ''):
    """Decode declared public response text without guessing article content.

    httpx defaults header-less HTML to UTF-8 and does not consult HTML meta.
    Preserve explicit HTTP charset priority, then BOM/meta, and retain decoding
    errors as replacement characters so the existing completeness check fails.
    """
    declared='';source='utf8_default'
    header=re.search(r'charset\s*=\s*["\x27]?([\w.:-]+)',content_type,re.I)
    if header:declared=header[1];source='http_header'
    if not declared:
        for signature,encoding in ((codecs.BOM_UTF32_BE,'utf-32'),(codecs.BOM_UTF32_LE,'utf-32'),
                                   (codecs.BOM_UTF8,'utf-8-sig'),(codecs.BOM_UTF16_BE,'utf-16'),(codecs.BOM_UTF16_LE,'utf-16')):
            if data.startswith(signature):declared=encoding;source='bom';break
    if not declared:
        # Only declarations in the document header are considered. This is not
        # statistical detection and cannot invent missing/hidden body text.
        head=data[:16384].split(b'</head>',1)[0].decode('latin-1')
        for meta in BeautifulSoup(head,'html.parser').find_all('meta'):
            value=meta.get('charset','')
            if not value and str(meta.get('http-equiv','')).lower()=='content-type':
                match=re.search(r'charset\s*=\s*["\x27]?([\w.:-]+)',meta.get('content',''),re.I)
                value=match[1] if match else ''
            if value:declared=str(value).strip();source='html_meta';break
    encoding=declared or 'utf-8'
    # Browsers interpret the legacy gb2312 label using the GBK-compatible
    # mapping. GB18030 is a strict superset, including those valid pages.
    if encoding.lower().replace('_','-') in ('gb2312','gb-2312','gbk','x-gbk'):encoding='gb18030'
    try:encoding=codecs.lookup(encoding).name
    except LookupError:encoding='utf-8';source+=':unsupported_declaration'
    text=data.decode(encoding,errors='replace')
    return text,{'response_encoding':encoding,'charset_source':source,'declared_charset':declared,
                 'decoding_replacement_characters':text.count('\ufffd')}


def fetch_public(url: str, *, respect_robots: bool = False, timeout: int = 18, max_bytes: int = MAX_BYTES, admission_check=None) -> dict:
    """Fetch bounded bytes with validated, pinned redirect targets and no cookies."""
    current = safe_url(url)
    for _ in range(6):
        if admission_check is not None:admission_check(current)
        if respect_robots:
            if admission_check is None:_check_robots(current)
            else:_check_robots(current,admission_check=admission_check)
        current, target, host, hostname = _pinned_target(current)
        with _public_request_slot(current),httpx.Client(follow_redirects=False, timeout=timeout, trust_env=False) as client:
            try:
                with client.stream('GET', target,
                                   headers={'Host': host, 'User-Agent': USER_AGENT,
                                            'Accept': 'text/html,application/xhtml+xml,application/xml,text/plain,*/*;q=0.5'},
                                   extensions={'sni_hostname': hostname}) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get('location')
                        if not location:
                            raise AcquisitionError('来源重定向缺少目标地址')
                        current = safe_url(urljoin(current, location))
                        continue
                    if response.status_code in (401, 403, 407, 429, 451):
                        raise _response_error(response,True)
                    response.raise_for_status()
                    data = bytearray()
                    for part in response.iter_bytes():
                        data.extend(part)
                        if len(data) > max_bytes:
                            raise AcquisitionError('来源响应超过安全大小上限；未截断后当作完整正文')
                    decoded,encoding_evidence=decode_public_text(bytes(data),response.headers.get('content-type',''))
                    return {'url': current, 'body': bytes(data), 'text': decoded,**encoding_evidence,
                            'content_type': response.headers.get('content-type', ''), 'status_code': response.status_code,
                            'headers': dict(response.headers),'transport_kind':'validated_public_http'}
            except httpx.HTTPStatusError as exc:
                raise _response_error(exc.response) from exc
            except httpx.HTTPError as exc:
                raise AcquisitionError('公开来源连接失败：' + type(exc).__name__) from exc
    raise AcquisitionError('来源重定向次数超过上限')


def _read_robots_policy_cache(origin):
    # Public policy only. A failed or stale/corrupt cache never grants access.
    path=PUBLIC_ROBOTS_ROOT/(hashlib.sha256(origin.encode()).hexdigest()+'.json')
    try:
        record=json.loads(path.read_text('utf-8'))
        age=time.time()-float(record['observed_at'])
        text=record['text'];status=record['http_status']
        if record['origin']!=origin or status not in (200,404) or not 0<=age<3600: return None
        if not isinstance(text,str) or hashlib.sha256(text.encode()).hexdigest()!=record['text_sha256']:return None
        if status==404 and text:return None
        parser=RobotFileParser(origin+'/robots.txt') if status==200 else None
        if parser is not None:parser.parse(text.splitlines())
        return (time.monotonic()-age,parser)
    except (OSError,ValueError,TypeError,KeyError):return None

def _save_robots_policy_cache(origin,status,text):
    # Never saves cookies, request credentials, headers, or failed authorization.
    if status not in (200,404):raise ValueError('Only successfully checked public robots policy can be cached')
    PUBLIC_ROBOTS_ROOT.mkdir(exist_ok=True,parents=True)
    record={'origin':origin,'observed_at':time.time(),'http_status':status,'text':text,
            'text_sha256':hashlib.sha256(text.encode()).hexdigest(),'policy_scope':'public robots.txt only; not article access or evidence'}
    _write_pacing_state(PUBLIC_ROBOTS_ROOT/(hashlib.sha256(origin.encode()).hexdigest()+'.json'),record)

def _check_robots(url, *, admission_check=None):
    p = urlsplit(url)
    origin = urlunsplit((p.scheme, p.netloc, '', '', ''))
    cached = _ROBOTS.get(origin)
    if not cached or time.monotonic() - cached[0] > 3600:
        cached=_read_robots_policy_cache(origin)
        if cached:_ROBOTS[origin]=cached
    if not cached or time.monotonic() - cached[0] > 3600:
        try:
            kwargs={'respect_robots':False,'max_bytes':512000}
            if admission_check is not None:kwargs['admission_check']=admission_check
            raw = fetch_public(origin + '/robots.txt', **kwargs)
        except AcquisitionError as exc:
            if 'HTTP 404' in str(exc):
                parser = None
                _save_robots_policy_cache(origin,404,'')
            else:
                error=AccessRestricted('无法核实官网 robots.txt，暂不自动采集：' + str(exc))
                for key in ('status_code','content_type','retry_after'):
                    if hasattr(exc,key):setattr(error,key,getattr(exc,key))
                error.stage='robots_check'
                raise error from exc
        else:
            parser = RobotFileParser(origin + '/robots.txt')
            parser.parse(raw['text'].splitlines())
            if raw.get('status_code')==200 and raw.get('transport_kind')=='validated_public_http':
                _save_robots_policy_cache(origin,200,raw['text'])
        _ROBOTS[origin] = (time.monotonic(), parser)
    else:
        parser = cached[1]
    if parser and not parser.can_fetch(USER_AGENT, url):
        raise AccessRestricted('官网 robots.txt 不允许自动读取此路径')


def _empty(url, source_kind):
    return {'url': url, 'original_url': '', 'source_kind': source_kind, 'title': '', 'publisher': '',
            'author': '', 'published_at': None, 'collected_at': utcnow(), 'html': '', 'markdown': '',
            'paragraphs': [], 'assets': [], 'links': [], 'tables': [], 'integrity_status': 'PARSE_FAILED',
            'integrity_checks': {}, 'content_hash': '', 'analysis_allowed': False, 'metadata': {}}


def public_receipt_url(url):
    """Keep the actual route without propagating transient challenge secrets."""
    parsed=urlsplit(str(url or ''))
    pairs=[(key,'[REDACTED]' if re.search(r'token|ticket|skey|pass|secret|cookie|auth',key,re.I) else value)
           for key,value in parse_qsl(parsed.query,keep_blank_values=True)]
    return urlunsplit((parsed.scheme,parsed.netloc,parsed.path,urlencode(pairs),''))


def script_access_challenge(text):
    """Recognize a small, otherwise empty access-control script response.

    Inspect static markers only. Never execute code, derive a response cookie,
    or expose challenge parameters. Ordinary pages discussing security retain
    their normal parser path.
    """
    if isinstance(text,bytes):
        if len(text)>128*1024 or text.lstrip().startswith(b'%PDF-'):return False
        text=text.decode('utf-8','replace')
    if not isinstance(text,str) or len(text)>128*1024 or text.lstrip().startswith('%PDF-') or '<script' not in text.lower():
        return False
    soup=BeautifulSoup(text,'html.parser')
    scripts='\n'.join(node.get_text() for node in soup.select('script'))
    # Recognize only static, otherwise empty interstitials. A MIME declaration
    # cannot turn a cookie/redirect script into a PDF. Never evaluate the script,
    # derive a cookie, or treat this operational hold as proof of a CAPTCHA.
    cookie_reload = ('acw_sc__v2' in scripts and re.search(r'\barg1\s*=',scripts)
                     and 'location' in scripts and 'reload' in scripts)
    cookie_redirect = ('EO_Bot_Ssid' in scripts and '__tst_status' in scripts
                       and 'location.href' in scripts and 'setTimeout' in scripts)
    empty_reload = (len(text)<4096 and bool(re.fullmatch(
        r'\s*(?:(?:window|document)\s*\.\s*)?location\s*\.\s*reload\s*\(\s*\)\s*;?\s*',scripts)))
    if not (cookie_reload or cookie_redirect or empty_reload):
        return False
    if soup.select_one('article,[itemprop="articleBody"],h1,h2'):
        return False
    for node in soup.select('script,style,noscript'):node.decompose()
    return len(soup.get_text(' ',strip=True))<80


def failure_category(text='',http_status=None,response_url='',body_found=False):
    """Deletion, authentication and parsing failures have different remedies."""
    if script_access_challenge(text):return 'ACCESS_RESTRICTED'
    if http_status==410 or re.search(r'该内容已被发布者删除|此内容因违规|该公众号已注销|内容已删除|page\s+(?:was\s+)?deleted|article\s+(?:was\s+)?removed',text,re.I):
        return 'PAGE_DELETED'
    if http_status==404:return 'PAGE_NOT_FOUND'
    if http_status==429:return 'RATE_LIMITED'
    if re.search(r'captcha|wappoc_appmsgcaptcha',urlsplit(str(response_url)).path,re.I) or re.search(r'环境异常|请完成验证|完成验证后|verify you are human|captcha',text,re.I):
        return 'AUTH_REQUIRED'
    if http_status in (401,403,407,451):return 'ACCESS_RESTRICTED'
    if re.search(r'付费后阅读全文|订阅后阅读全文|登录后阅读全文|login required|paywall',text,re.I):return 'AUTHORIZATION_REQUIRED'
    if http_status and http_status>=400:return 'HTTP_ERROR'
    return 'PARSE_FAILED' if not body_found else ''


def _text(node):
    return node.get_text(' ', strip=True) if node else ''


def _meta(soup, key):
    node = soup.find('meta', attrs={'property': key}) or soup.find('meta', attrs={'name': key})
    return node.get('content', '').strip() if node else ''


def _paragraphs(body):
    result = []
    # Group text by the nearest block in DOM order, including bare text and spans.
    # This avoids silently dropping section-only WeChat layouts or standalone links.
    block_tags = {'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'li', 'blockquote', 'pre', 'td', 'th', 'section', 'div', 'figcaption'}
    owner_previous = None
    for node in body.descendants:
        if not isinstance(node, NavigableString) or isinstance(node, Comment):
            continue
        value = str(node).strip()
        if not value:
            continue
        owner = node.parent
        while owner is not body and owner.name not in block_tags:
            owner = owner.parent
        if result and owner is owner_previous:
            result[-1]['text'] += ' ' + value
        else:
            kind = owner.name if owner.name in block_tags - {'section', 'div', 'figcaption'} else 'p'
            result.append({'id': 'p' + str(len(result) + 1), 'text': value, 'kind': kind})
        owner_previous = owner
    return result


def _asset_url(value, url):
    if not value:
        return ''
    if value.startswith('data:'):
        return '[embedded]'
    candidate = urljoin(url, value)
    p = urlsplit(candidate)
    return candidate if p.scheme in ('http', 'https') else ''


# Navigation regions can contain semantically named article teaser cards.
# Match UI structure, not publisher hosts or words in the article's text.
_NAVIGATION_COMPONENT = re.compile(
    r'^(?:global|site|primary|secondary|main|top|utility|header|footer|mobile|desktop|mega)[-_]?(?:nav(?:igation|bar)?|menu)(?:$|[-_])'
    r'|^(?:nav(?:igation|bar)?|menu|menubar)(?:$|[-_](?:menu|submenu|card|item|link|list|wrapper|container|content|panel|group|section)(?:$|[-_]))'
    r'|(?:^|[-_])(?:nav|submenu|menubar)(?:$|[-_])', re.I)


def _is_navigation_region(node):
    if node.name == 'nav':
        return True
    roles = str(node.get('role') or '').casefold().split()
    if any(role in {'navigation', 'menu', 'menubar'} for role in roles):
        return True
    names = [str(node.get('id') or ''), *(node.get('class') or [])]
    return any(_NAVIGATION_COMPONENT.search(str(name)) for name in names)


def _outside_navigation(nodes):
    return [node for node in nodes
            if not any(_is_navigation_region(parent) for parent in (node, *node.parents)
                       if getattr(parent, 'attrs', None) is not None)]


def _article_header_metadata(soup, body):
    """Read a unique article header related to this body; never mutate body DOM.

    Article section h1 tags and recommendation-card dates are not publication
    metadata. This is a structural rule, not a publisher/URL allowlist.
    """
    if body is None:return {}
    header_selector='.article-header, .post-header, .entry-header'
    excluded=re.compile(r'(?:^|[-_])(?:related|recommended?|recommendations?|sidebar|other-article|comments?)(?:$|[-_])',re.I)
    headers=[]
    for node in _outside_navigation(soup.select(header_selector)):
        ancestors=[node,*node.parents]
        if any(getattr(parent,'name',None)=='aside' or any(excluded.search(str(name)) for name in
               [str(parent.get('id') or ''),*(parent.get('class') or [])])
               for parent in ancestors if getattr(parent,'attrs',None) is not None):continue
        # The header is inside the selected body, or its immediate wrapper also
        # contains that body (common header + article-body sibling templates).
        if not (any(parent is body for parent in node.parents) or
                any(parent is node.parent for parent in body.parents)):continue
        headers.append(node)
    if len(headers)!=1:return {}
    header=headers[0]
    def location(node):
        return header.name+''.join('.'+x for x in header.get('class') or [])+' '+node.name+''.join('.'+x for x in node.get('class') or [])
    def unique(selector, value):
        nodes=_outside_navigation(header.select(selector))
        values={}
        for node in nodes:
            text=value(node).strip()
            if text:values.setdefault(text,node)
        return next(iter(values.items())) if len(values)==1 else ('',None)
    result={}
    headline,node=unique('[itemprop="headline"], .article-title, .post-title, .entry-title, .title, h1',_text)
    if node is not None and 2<=len(headline)<=500 and not node.select_one('a[href]'):
        result['title']=headline
        result['title_evidence']={'selector':location(node),'value':headline,'method':'explicit_unique_article_header'}
    byline,node=unique('[rel="author"], [itemprop="author"], .author-name, .author.name, .byline, .author',_text)
    if node is not None and len(byline)<=160:
        author=re.sub(r'^(?:作者|撰文|Author|By)\s*[:：｜|]?\s*','',byline,flags=re.I).strip()
        if author:
            result['author']=author
            result['author_evidence']={'selector':location(node),'value':byline,'method':'explicit_header_byline'}
    date_value,node=unique('[itemprop="datePublished"], time[datetime], .publish-date, .published-date, .time, .date',
                           lambda n:str(n.get('datetime') or n.get('content') or _text(n)))
    if node is not None:
        match=re.fullmatch(r'\s*(?:发布时间|发布于|Published)?\s*[:：]?\s*(\d{4})[年./-](\d{1,2})[月./-](\d{1,2})(?:日)?(?:[T\s].*)?',date_value,re.I)
        if match:
            try:published=datetime(*(int(x) for x in match.groups())).date().isoformat()
            except ValueError:pass
            else:
                result['published_at']=published
                result['published_at_evidence']={'selector':location(node),'value':date_value,'method':'explicit_visible_publication_date'}
    return result


def _36kr_publication_header(soup,body,url):
    """Current article's visible date outranks a transient 36kr head timestamp.

    Keep day precision: the header has no explicit timezone. Never use dates
    from recommendation cards, a different canonical article, or global JSON.
    This only adds metadata evidence; it does not change body/paragraph hashes.
    """
    # ad.36kr.com serves the same single-story template and explicitly links
    # its canonical URL to 36kr.com with the identical article ID. Do not
    # generalize this allowlist to arbitrary subdomains.
    published_hosts=('36kr.com','www.36kr.com','ad.36kr.com')
    parsed=urlsplit(url);host=(parsed.hostname or '').lower()
    if host not in published_hosts or not re.fullmatch(r'/p/[0-9]+/?',parsed.path) or body is None:return {}
    canonical=soup.select_one('link[rel="canonical"]')
    cited=[_meta(soup,'og:url'),canonical.get('href','') if canonical else '']
    for value in filter(None,cited):
        target=urlsplit(urljoin(url,value))
        if (target.hostname or '').lower() not in published_hosts or target.path.rstrip('/')!=parsed.path.rstrip('/'):return {}
    wrappers=[]
    for node in _outside_navigation(soup.select('.article-wrapper')):
        if not (node is body or any(parent is body for parent in node.parents)
                or any(parent is node for parent in body.parents)):continue
        titles=node.select('h1.article-title')
        dates=node.select('.article-title-icon .item-time')
        if len(titles)!=1 or len(dates)!=1:continue
        # The timestamp belongs to the same small header block as the h1.
        if titles[0].parent is not dates[0].parent.parent:continue
        wrappers.append((titles[0],dates[0]))
    if len(wrappers)!=1:return {}
    title_node,date_node=wrappers[0];value=_text(date_node)
    match=re.fullmatch(r'[·\s]*(\d{4})年(\d{1,2})月(\d{1,2})日\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*',value)
    if not match:return {}
    try:stamp=datetime(*(int(x or 0) for x in match.groups()))
    except ValueError:return {}
    return {'published_at':stamp.date().isoformat(),'published_at_evidence':{
        'method':'36kr_current_article_visible_header','selector':'.article-wrapper h1.article-title + .article-title-icon .item-time',
        'value':value,'header_title':_text(title_node),'current_article_url':url,
        'precision':'calendar_day','time_literal':stamp.strftime('%H:%M:%S'),
        'timezone':'NOT_EXPLICIT_IN_HEADER','previous_head_meta':_meta(soup,'article:published_time')}}


def _publisher_article_body(soup,url):
    """Known single-story templates, scoped to their genuine publisher routes.

    Do not generalize rich-text/Content divs to arbitrary sites or collection
    pages. All normal restriction, truncation, structure and asset checks still
    run after locating the complete body container.
    """
    parsed=urlsplit(url);host=(parsed.hostname or '').lower().removeprefix('www.')
    profiles=(
        ('generalcatalyst.com',r'^/stories/[^/]+/?$','.c-story-content .text-rich-text.in-blog','generalcatalyst_story'),
        ('sinovationventures.com',r'^/blog/[^/]+/?$','.s-blog-body','sinovation_blog'),
        ('sequoiacap.com',r'^/article/[^/]+/?$','main section[data-framer-name="Content"]','sequoia_story'),
    )
    for domain,path,selector,profile in profiles:
        if host!=domain or not re.fullmatch(path,parsed.path):continue
        matches=_outside_navigation(soup.select(selector))
        # Some publishers reuse the same class for the real article and an
        # empty share/footer component. Keep a unique structured outer root,
        # never the longest text or the first matching teaser.
        structured=[node for node in matches if len(node.select('p'))>=2]
        candidate_ids={id(node) for node in structured}
        candidates=[node for node in structured if not any(id(parent) in candidate_ids for parent in node.parents)]
        if len(candidates)!=1 or not soup.select_one('h1'):continue
        # A summary-card section is a collection of destinations, not one body.
        if len(candidates[0].select('article'))>1 or len(candidates[0].select('[data-framer-name="Article"]'))>1:continue
        return candidates[0],{'body_selector':selector,'publisher_layout':profile,
                              'body_locator_scope':'known_publisher_single_article_route'}
    return None,{}


def _current_page_schema_types(soup,url):
    """Identify the current article without losing canonical collection pages.

    Root/@graph CollectionPage nodes still describe directories when their
    canonical URL is the parent/latest alias (pagination and daily indexes).
    Only a NewsArticle/Article explicitly matching this URL can disambiguate
    an unrelated root collection. Nested isPartOf never redefines the page.
    """
    from urllib.parse import unquote
    def identity(value):
        canonical=canonical_url(urljoin(url,str(value)))
        parts=urlsplit(canonical)
        return urlunsplit((parts.scheme,parts.netloc,unquote(parts.path),parts.query,''))
    try:current=identity(url)
    except (ValueError,AcquisitionError):return set()
    page_nodes=[]
    for script in soup.select('script[type="application/ld+json"]'):
        try:parsed=json.loads(script.string or script.get_text())
        except (TypeError,ValueError):continue
        roots=parsed if isinstance(parsed,list) else [parsed]
        for root in roots:
            if not isinstance(root,dict):continue
            nodes=[root,*root.get('@graph',[])] if isinstance(root.get('@graph',[]),list) else [root]
            for node in nodes:
                if not isinstance(node,dict):continue
                kinds=node.get('@type',[]);kinds=[kinds] if isinstance(kinds,str) else kinds
                if not isinstance(kinds,list):continue
                kinds={str(kind).rsplit('/',1)[-1].rsplit('#',1)[-1] for kind in kinds}
                value=node.get('url') or node.get('@id')
                main=node.get('mainEntityOfPage')
                value=value or (main.get('@id') if isinstance(main,dict) else main)
                try:node_identity=identity(value) if value else None
                except (ValueError,AcquisitionError):node_identity=None
                page_nodes.append((kinds,node_identity))
    current_article=any(node_identity==current and kinds & {'Article','NewsArticle','BlogPosting'}
                        for kinds,node_identity in page_nodes)
    types=set()
    for kinds,node_identity in page_nodes:
        if node_identity in (None,current):types.update(kinds)
        elif not current_article:types.update(kinds & {'CollectionPage','SearchResultsPage'})
    return types


def _institution_profile_directory(soup,url):
    """Two confirmed organization directories; never infer scope from prose alone."""
    parsed=urlsplit(url);identity=((parsed.hostname or '').lower(),parsed.path.rstrip('/'))
    if identity==('uniquebase.cn','/institutions/UB-I001'):
        roots=soup.select('main.page-width.detail-page')
        if len(roots)!=1:return {}
        main=roots[0];record=main.select_one('span.record-id')
        headings={_text(h) for h in main.select('section.detail-section h2')}
        if (not record or re.sub(r'\s+','',_text(record))!='UB-I001/机构档案'
                or '机构概览' not in headings
                or not any(h.startswith('机构资料') for h in headings)
                or not main.select_one('h1')):return {}
        return {'profile':'uniquebase_UB_I001_institution_profile',
                'root_selector':'main.page-width.detail-page','record_selector':'span.record-id',
                'record_label':_text(record),'section_headings':sorted(headings)}
    if identity==('svtr.ai','/orgs/shunwei-capital'):
        roots=soup.select('main');articles=roots[0].select('article') if len(roots)==1 else []
        if len(articles)!=1 or not articles[0].select_one('h1'):return {}
        article=articles[0]
        claims=[a for a in article.select('a[href]')
                if re.fullmatch(r'/claim/org/[0-9a-f-]{36}',urlsplit(a.get('href','')).path)
                and '认领档案' in _text(a)
                and '如果这是你所在的机构，点此认领' in str(a.get('title',''))
                and not a.find_parent(['blockquote','q','pre','code'])]
        headings={_text(h) for h in article.select('h2')}
        if (len(claims)!=1 or 'SVTR 市场位置' not in headings
                or '相关内容（来自创投评）' not in headings):return {}
        return {'profile':'svtr_shunwei_capital_org_profile','root_selector':'main article',
                'claim_href':claims[0].get('href'),'claim_label':_text(claims[0]),
                'section_headings':sorted(headings)}
    return {}


def parse_document(text: str, url: str, source_kind: str = 'wechat', format: str = 'html', title: str = '') -> dict:
    """Parse a complete response; FULL means automatic structural checks passed.

    This is document completeness, never independent verification of its claims.
    Images/video remain unverified and are represented as partial assets.
    """
    row = _empty(url, source_kind)
    if format.lower() in ('markdown', 'md', 'text', 'txt'):
        paragraphs = []
        for block in re.split(r'\n+' if format.lower() in ('text', 'txt') else r'\n\s*\n', text.strip()):
            if not block.strip():
                continue
            heading = re.match(r'^(#{1,6})\s+(.+)', block)
            paragraphs.append({'id': 'p' + str(len(paragraphs) + 1), 'kind': 'h' + str(len(heading[1])) if heading else 'p',
                               'text': heading[2] if heading else block.strip()})
        assets = [{'type': 'img', 'url': _asset_url(m[1], url), 'caption': m[0], 'verified': False}
                  for m in re.findall(r'!\[([^\]]*)\]\(([^\s)]+)(?:[^)]*)\)', text)]
        checks = {'article_body_found': bool(paragraphs), 'paragraph_structure': len(paragraphs) >= 2,
                  'no_restriction': not bool(RESTRICTION.search(text)), 'no_truncation': not bool(TRUNCATION.search(text)),
                  'valid_encoding': '\ufffd' not in text, 'scope': 'complete_imported_file', 'method': 'automatic_structural_checks'}
        complete = all(checks[k] for k in ('article_body_found', 'paragraph_structure', 'no_restriction', 'no_truncation', 'valid_encoding'))
        status = ('TEXT_COMPLETE_ASSETS_PARTIAL' if assets else 'FULL_VERIFIED') if complete else 'PARTIAL_CONTENT' if paragraphs else 'PARSE_FAILED'
        row.update(title=title or next((p['text'] for p in paragraphs if p['kind'].startswith('h')), '导入文档'),
                   markdown=text, paragraphs=paragraphs, assets=assets, integrity_checks=checks, integrity_status=status,
                   analysis_allowed=complete, content_hash=hashlib.sha256(text.encode()).hexdigest())
        if not checks['no_restriction']:
            row.update(integrity_status='ACCESS_RESTRICTED', analysis_allowed=False)
        return row
    soup = BeautifulSoup(text, 'html.parser')
    page_text = soup.get_text(' ', strip=True)
    is_wechat = source_kind == 'wechat' or urlsplit(url).hostname == 'mp.weixin.qq.com'
    candidates = soup.select('#js_content') if is_wechat else soup.select('article, [itemprop="articleBody"], .article-content, .article_content, .post-content, .entry-content, #articleContent, #article-content, .news-content, .content-article, .rich_media_content, .nd-inner.paragraph, .article-body, .article-detail-content, .news-detail-content')
    eligible_candidates = _outside_navigation(candidates)
    row['metadata']['navigation_body_candidates_rejected'] = len(candidates) - len(eligible_candidates)
    body = eligible_candidates[0] if eligible_candidates else None
    confidence = 'article_container' if body is not None else ''
    if not body and not is_wechat:
        body,locator_evidence=_publisher_article_body(soup,url)
        if body is not None:confidence='publisher_article_layout';row['metadata'].update(locator_evidence)
    if not body and not is_wechat:
        mains = _outside_navigation(soup.select('main, [role="main"]'))
        body = mains[0] if mains else None
        confidence = 'main_container' if body else ''
    header_metadata=_article_header_metadata(soup,body) if not is_wechat else {}
    row.update(title=title or _text(soup.select_one('#activity-name')) or _meta(soup, 'og:title') or header_metadata.get('title') or next((_text(h) for h in _outside_navigation(soup.select('h1'))), '') or _text(soup.title),
               publisher=_text(soup.select_one('#js_name')) or _meta(soup, 'og:site_name'),
               author=_text(soup.select_one('#js_author_name')) or _meta(soup, 'author') or header_metadata.get('author',''),
               published_at=_meta(soup, 'article:published_time') or _meta(soup, 'pubdate') or _meta(soup, 'date') or header_metadata.get('published_at'))
    specific_header=_36kr_publication_header(soup,body,url) if not is_wechat else {}
    if specific_header:
        row['published_at']=specific_header['published_at']
        row['metadata']['published_at_evidence']=specific_header['published_at_evidence']
    for field in ('title','author','published_at'):
        if header_metadata.get(field) and row[field]==header_metadata[field]:
            row['metadata'][field+'_evidence']=header_metadata[field+'_evidence']
    if not row['published_at']:
        date_node = soup.select_one('time[datetime], .nd-date, .publish-date, .published-date')
        date_value = date_node.get('datetime') or _text(date_node) if date_node else ''
        date_match = re.search(r'(\d{4})[年./-](\d{1,2})[月./-](\d{1,2})', date_value)
        if date_match:
            try:
                row['published_at'] = datetime(*(int(x) for x in date_match.groups())).date().isoformat()
            except ValueError:
                pass
    if row['metadata'].get('publisher_layout')=='generalcatalyst_story':
        if not row['published_at']:
            date_value=_text(soup.select_one('.news_hero-content .news_content-last'))
            try:row['published_at']=datetime.strptime(date_value,'%B %d, %Y').date().isoformat()
            except ValueError:pass
            else:row['metadata']['published_at_evidence']={'selector':'.news_hero-content .news_content-last',
                'value':date_value,'method':'explicit_visible_publication_date'}
        if not row['author']:row['author']=_text(soup.select_one('.news_hero-content .news_author-name'))
    if is_wechat:
        stamp = re.search(r'(?:var\s+)?(?:ct|publish_time)\s*[:=]\s*["\x27]?(\d{10})', text)
        if stamp:
            try:
                row['published_at'] = datetime.fromtimestamp(int(stamp[1]), timezone.utc).isoformat()
            except (ValueError, OverflowError, OSError):
                pass
        biz = re.search(r'(?:var\s+)?biz\s*=\s*["\x27]([^"\x27]+)', text)
        row['metadata']['wechat_biz'] = parse_qs(urlsplit(url).query).get('__biz', [''])[0] or (biz[1] if biz else '')
        row['metadata']['account_identity_verified'] = False
    # A short access challenge is detected even when the surrounding DOM mimics an article.
    script_challenge=script_access_challenge(text)
    restricted = script_challenge or bool(RESTRICTION.search(page_text)) and (not body or len(_text(body)) < 500)
    restriction_reason='ACCESS_RESTRICTED' if script_challenge else failure_category(page_text,response_url=url,body_found=body is not None)
    if restriction_reason in ('PAGE_DELETED','AUTH_REQUIRED') and (not body or len(_text(body))<500):
        restricted=True
    if restricted:
        row['metadata'].update(failure_category=restriction_reason or 'ACCESS_RESTRICTED',
            restriction_category=('page_deleted' if restriction_reason=='PAGE_DELETED' else
                                  'verification_required' if restriction_reason=='AUTH_REQUIRED' else 'access_restricted'))
    checks = {'article_body_found': body is not None, 'body_locator': confidence,
              'no_restriction': not restricted, 'no_truncation': True, 'valid_encoding': '\ufffd' not in page_text,
              'paragraph_structure': False, 'navigation_cleaned': False,
              'method': 'automatic_structural_checks', 'scope': 'public_article_response'}
    directory_path=is_directory_url(url)
    page_schema_types=_current_page_schema_types(soup,url)
    collection_schema=bool(page_schema_types & {'CollectionPage','SearchResultsPage'})
    if page_schema_types:row['metadata']['current_page_schema_types']=sorted(page_schema_types)
    multiple_article_cards=bool(body is not None and body.name=='article' and body.parent
                               and len(body.parent.find_all('article',recursive=False))>1)
    checks['not_directory_page']=not (not is_wechat and (directory_path or collection_schema or multiple_article_cards))
    profile_evidence=_institution_profile_directory(soup,url) if not is_wechat else {}
    checks['not_institution_profile_directory']=not bool(profile_evidence)
    if profile_evidence:
        checks['not_directory_page']=False
        row['metadata'].update(completeness_scope='INSTITUTION_PROFILE_DIRECTORY',
            institution_profile_evidence=profile_evidence,record_type='UNCLASSIFIED_PAGE',
            linked_original_article_bodies_verified=False,
            research_evidence_permission='METADATA_LEADS_ONLY_UNTIL_ORIGINAL_READ')
    if not body:
        row.update(integrity_checks=checks, integrity_status='ACCESS_RESTRICTED' if restricted else 'TITLE_ONLY' if row['title'] else 'PARSE_FAILED')
        if restricted:
            row['error'] = '公开入口返回验证、删除或访问限制页；未获取正文'
        return row
    # Hidden recommendation/SEO trees may sit inside a broad article container.
    # Read only explicit static visibility declarations; do not execute CSS/JS
    # or guess that a class name, opacity, or a collapsed reader hides evidence.
    hidden_nodes=[]
    for node in body.find_all(True):
        declarations=str(node.get('style','')).split(';')
        inline_hidden=any(re.fullmatch(
            r'\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\s*(?:!\s*important\s*)?',
            declaration,re.I) for declaration in declarations)
        if node.has_attr('hidden') or inline_hidden:hidden_nodes.append(node)
    hidden_ids={id(node) for node in hidden_nodes}
    hidden_roots=[node for node in hidden_nodes
                  if not any(id(parent) in hidden_ids for parent in node.parents)]
    for node in hidden_roots:node.decompose()
    row['metadata']['hidden_regions_removed_from_body']=len(hidden_roots)
    # Navigation embedded within a real body is chrome, not article text.
    navigation_nodes = [node for node in body.find_all(True) if _is_navigation_region(node)]
    navigation_ids = {id(node) for node in navigation_nodes}
    navigation_roots = [node for node in navigation_nodes
                        if not any(id(parent) in navigation_ids for parent in node.parents)]
    for node in navigation_roots:
        node.decompose()
    row['metadata']['navigation_regions_removed_from_body'] = len(navigation_roots)
    # The publisher's AI reading assistant is a generated UI summary, outside
    # the author's article. Preserve original response bytes separately while
    # excluding this exact known component from new article evidence.
    assistant_nodes=body.select('#newsaiinvestor,.newsaiinvestor')
    assistant_ids={id(node) for node in assistant_nodes}
    assistant_roots=[node for node in assistant_nodes
                     if not any(id(parent) in assistant_ids for parent in node.parents)]
    for node in assistant_roots:node.decompose()
    row['metadata']['generated_assistant_regions_removed_from_body']=len(assistant_roots)
    # Keep a clean article fragment; never return executable source HTML to the reader.
    for node in body.select('script,style,nav,footer,form,button,noscript,.related-posts,.recommend,.recommendation,.share,.advertisement'):
        node.decompose()
    checks['navigation_cleaned'] = True
    # A newsletter of repeated teaser cards links to articles; the summaries
    # are not the full bodies of those linked articles, however long the page.
    teaser_destinations=set()
    if not is_wechat and re.search(r'/newsletter(?:/|$)',urlsplit(url).path,re.I):
        for anchor in body.select('a[href]'):
            if not re.fullmatch(r'read\s+more',_text(anchor),re.I):continue
            card=anchor.parent
            if card and len(card.select('h2,h3'))==1 and card.select_one('p'):
                target=_asset_url(anchor.get('href',''),url)
                if target:teaser_destinations.add(target)
    digest_index=len(teaser_destinations)>=3
    checks['not_digest_index']=not digest_index
    if digest_index:
        checks['not_directory_page']=False
        row['metadata'].update(completeness_scope='DIGEST_INDEX',
            digest_evidence={'distinct_teaser_destinations':len(teaser_destinations),
                             'basis':'multiple_heading_summary_read_more_cards'})
    # This publisher component is an article introduction sidebar, not the
    # in-depth material promised by its description. Short real articles pass.
    description=body.select_one('.cmp-article-side-panel-content p.description')
    intro_only=bool(not is_wechat and (urlsplit(url).hostname or '').removeprefix('www.').lower()=='jpmorgan.com'
        and 'cmp-article-side-panel-container' in (body.get('class') or []) and description
        and re.match(r'\s*Dive into in-depth\b',_text(description),re.I)
        and all(node is description or any(c in (node.get('class') or []) for c in ('eyebrow','date'))
                for node in body.select('p')))
    # A known news digest explicitly distinguishes its generated interpretations
    # from the linked articles. The digest's complete HTML is not those bodies.
    ai_digest_cards=[]
    if (urlsplit(url).hostname or '').lower().removeprefix('www.')=='aicxd.com' and re.fullmatch(
            r'/ai-hot/daily/\d{4}-\d{2}-\d{2}/?',urlsplit(url).path):
        for card in body.select('.art'):
            label=card.select_one('details.a-read > summary.a-badge')
            footer=card.select_one('details.a-read .a-an p.an-mark')
            if (label and footer and card.select_one('h4.a-title') and card.select_one('a.a-link[href]')
                and re.sub(r'\s+','',_text(label))=='AI解读'
                and re.sub(r'\s+','',_text(footer))=='本内容由AI生成，仅供参考，请注意甄别'):
                ai_digest_cards.append(card)
    checks['not_explicit_ai_news_digest']=not bool(ai_digest_cards)
    if ai_digest_cards:
        row['metadata'].update(completeness_scope='PUBLISHER_AI_NEWS_DIGEST',
            explicitly_generated_news_cards=len(ai_digest_cards),
            linked_original_article_bodies_verified=False,
            research_evidence_permission='METADATA_LEADS_ONLY_UNTIL_ORIGINAL_READ')
    # This exact publisher disclosure refers to the article itself, not a
    # quoted example or one AI-assisted paragraph inside a human article.
    generated_body_marker='市场有风险，投资需谨慎。本文为AI基于第三方数据生成，仅供参考，不构成个人投资建议。'
    generated_article=False
    if (urlsplit(url).hostname or '').lower()=='finance.jrj.com.cn':
        markers=[p for p in body.select('p') if _text(p)==generated_body_marker
                 and not p.find_parent(['blockquote','q','pre','code'])]
        generated_article=len(markers)==1 and markers[0].parent is body and 'article_content' in (body.get('class') or [])
    checks['not_publisher_generated_article']=not generated_article
    if generated_article:
        row['metadata'].update(completeness_scope='PUBLISHER_DECLARED_AI_ARTICLE',
            generation_marker_text=generated_body_marker,
            research_evidence_permission='CANDIDATE_ONLY_UNTIL_ORIGINAL_READ',
            linked_original_article_bodies_verified=False)
    checks['not_intro_only']=not intro_only
    if intro_only:row['metadata']['completeness_scope']='INTRO_ONLY'
    paragraphs = _paragraphs(body)
    body_text = '\n\n'.join(p['text'] for p in paragraphs)
    document_viewers=body.select('[data-pdf-url], .pdf-viewer')
    placeholder_text=re.compile(r'(?:loading(?:\.{3}|…)?|[-–—])',re.I)
    unread_document_placeholder=bool(document_viewers and body.select_one('canvas')
        and any(re.fullmatch(r'loading(?:\.{3}|…)?',p['text'].strip(),re.I) for p in paragraphs)
        and all(placeholder_text.fullmatch(p['text'].strip()) or p['text'].strip()==row['title'] for p in paragraphs))
    checks['not_unread_document_placeholder']=not unread_document_placeholder
    if unread_document_placeholder:row['metadata']['completeness_scope']='UNREAD_DOCUMENT_PLACEHOLDER'
    expected_text = re.sub(r'\s+', '', body.get_text(' ', strip=True))
    extracted_text = re.sub(r'\s+', '', body_text)
    # Detect significant text dropped by a custom/unsupported DOM layout.
    coverage = min(1.0, len(extracted_text) / max(1, len(expected_text)))
    checks['text_coverage_ratio'] = round(coverage, 4)
    checks['body_text_preserved'] = coverage >= .95
    checks['no_truncation'] = not bool(TRUNCATION.search(body_text))
    checks['paragraph_structure'] = len(paragraphs) >= 2 and any(p['kind'] in ('p', 'li', 'blockquote', 'td') for p in paragraphs)
    # A generic main element can be a search listing, so it needs article metadata.
    if confidence == 'main_container':
        checks['main_is_article'] = bool(_meta(soup, 'article:published_time') or _meta(soup, 'og:type') == 'article')
    assets = []
    for node in body.select('img,video,audio,iframe,embed,object'):
        value = node.get('data-src') or node.get('src') or node.get('data') or ''
        figure = node.find_parent('figure')
        caption = _text(figure.find('figcaption')) if figure else node.get('alt', '')
        assets.append({'type': node.name, 'url': _asset_url(value, url), 'caption': caption, 'verified': False,
                       'reason': '未下载及核验原始媒体'})
    for viewer in document_viewers:
        target=_asset_url(viewer.get('data-pdf-url',''),url)
        if target and not any(asset['url']==target for asset in assets):
            assets.append({'type':'pdf_document','url':target,'caption':'Embedded PDF document',
                           'verified':False,'reason':'仅发现PDF查看器链接，未取得及核验文档正文'})
    links = []
    for a in body.select('a[href]'):
        link = _asset_url(a.get('href', ''), url)
        if link:
            links.append({'url': link, 'text': _text(a), 'attachment': bool(re.search(r'\.(?:pdf|docx?|xlsx?|pptx?|zip)(?:\?|$)', link, re.I))})
    tables = []
    for table in body.select('table'):
        tables.append({'rows': [[_text(cell) for cell in tr.find_all(['th', 'td'], recursive=False)] for tr in table.find_all('tr')],
                       'caption': _text(table.find('caption'))})
    original = soup.select_one('#js_source_url, a[data-original-url]')
    if original:
        row['original_url'] = _asset_url(original.get('href') or original.get('data-original-url'), url)
    row['metadata']['reprint_detected'] = bool(re.search(r'本文转载|转载自|来源[：:]|reprinted from', body_text, re.I))
    complete = bool(row['title']) and all(checks[k] for k in ('article_body_found', 'no_restriction', 'no_truncation', 'valid_encoding', 'paragraph_structure', 'body_text_preserved','not_directory_page','not_digest_index','not_intro_only','not_unread_document_placeholder','not_explicit_ai_news_digest','not_publisher_generated_article')) and checks.get('main_is_article', True)
    status = 'ACCESS_RESTRICTED' if restricted else ('TEXT_COMPLETE_ASSETS_PARTIAL' if assets else 'FULL_VERIFIED') if complete else 'PARTIAL_CONTENT'
    markdown = '\n\n'.join(('#' * int(p['kind'][1:]) + ' ' if re.fullmatch(r'h[1-6]', p['kind']) else '- ' if p['kind'] == 'li' else '') + p['text'] for p in paragraphs)
    # Remove potentially active attributes and unsafe schemes, while retaining the saved fragment.
    for node in body.select('iframe,embed,object,base,link,meta'):
        node.decompose()
    for node in [body, *body.find_all(True)]:
        for key in list(node.attrs):
            if key.lower().startswith('on') or key.lower() in ('srcdoc', 'style'):
                del node.attrs[key]
        for key in ('href', 'src', 'data-src'):
            if key in node.attrs and re.match(r'\s*(?:javascript|vbscript|data):', str(node.attrs[key]), re.I):
                del node.attrs[key]
    row.update(html=str(body), markdown=markdown, paragraphs=paragraphs, assets=assets, links=links, tables=tables,
               integrity_checks=checks, integrity_status=status, analysis_allowed=complete,
               content_hash=hashlib.sha256(markdown.encode()).hexdigest())
    return row


def _metadata_only(row):
    row = dict(row)
    row.update(html='', markdown='', paragraphs=[], tables=[], integrity_status='TITLE_ONLY', analysis_allowed=False)
    row['metadata'] = {**row.get('metadata', {}), 'content_storage_allowed': False}
    return row


def acquire_url(url: str, source_kind: str = 'wechat', store_content: bool = True) -> dict:
    """Acquire public pages only; returning a failed row preserves the real reason."""
    row = _empty(url, source_kind)
    try:
        if source_kind == 'wechat':
            p = urlsplit(url)
            if p.scheme != 'https' or p.hostname != 'mp.weixin.qq.com' or not (p.path == '/s' or p.path.startswith('/s/')):
                raise AcquisitionError('公众号正文采集需要 HTTPS 微信原文链接；官网请使用官网采集类型')
        raw = fetch_public(url, respect_robots=source_kind in ('official', 'website', 'official_website','public_republication','public_media'))
        if 'application/pdf' in raw['content_type'].lower():
            row = import_file('article.pdf', raw['body'], raw['url'], store_content)
            row['source_kind'] = source_kind
        else:
            row = parse_document(raw['text'], raw['url'], source_kind=source_kind)
        if re.search(r'captcha|wappoc_appmsgcaptcha',urlsplit(raw['url']).path,re.I):
            row.update(integrity_status='ACCESS_RESTRICTED',analysis_allowed=False,html='',markdown='',paragraphs=[],
                       error='文章入口重定向到官方访问验证页；未取得正文')
            row['integrity_checks']['no_restriction']=False
        # The requested article is the durable identity. Captcha redirects often
        # contain an expiring token; they must never become new article URLs.
        if row['integrity_status'] in ('ACCESS_RESTRICTED','PARSE_FAILED','TITLE_ONLY'):
            row['url']=canonical_url(url)
        category=failure_category(raw['text'],raw['status_code'],raw['url'],bool(row['integrity_checks'].get('article_body_found')))
        if row['integrity_status']=='ACCESS_RESTRICTED' and category:
            row['metadata']['failure_category']=category
            row['metadata']['restriction_category']='page_deleted' if category=='PAGE_DELETED' else 'verification_required' if category=='AUTH_REQUIRED' else 'access_restricted'
        row['metadata'].update(http_status=raw['status_code'], content_type=raw['content_type'],actual_response_url=public_receipt_url(raw['url']), provider='public_url',
                               response_sha256=hashlib.sha256(raw['body']).hexdigest(),
                               content_storage_allowed=store_content)
        row['metadata'].update({key:raw[key] for key in ('response_encoding','charset_source','declared_charset','decoding_replacement_characters') if key in raw})
        # A missing/unsupported DOM selector must not discard the response that
        # could repair it later. Only explicitly stored public, non-challenge
        # HTML is archived; metadata-only requests retain no response body.
        if (store_content and raw.get('transport_kind')=='validated_public_http' and 'html' in raw['content_type'].lower()
            and row['integrity_status']!='ACCESS_RESTRICTED'):
            folder=PUBLIC_RESPONSE_ROOT
            folder.mkdir(parents=True,exist_ok=True)
            path=folder/(row['metadata']['response_sha256']+'.html')
            if not path.exists():path.write_bytes(raw['body'])
            row['metadata'].update(public_response_path=str(path),public_response_archived=True,
                public_response_archive_scope='public_html_without_session_credentials; not_fulltext_success')
    except AccessRestricted as exc:
        row.update(integrity_status='ACCESS_RESTRICTED', error=str(exc), integrity_checks={'no_restriction': False})
        row['metadata'].update(http_status=getattr(exc,'status_code',None),content_type=getattr(exc,'content_type',''),retry_after=getattr(exc,'retry_after',''),failure_stage=getattr(exc,'stage','article_request'),
                               failure_category=failure_category(str(exc),getattr(exc,'status_code',None),url) or 'ACCESS_RESTRICTED')
    except Exception as exc:
        if getattr(exc,'channel_state','') in ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED'):raise
        row.update(error=str(exc), integrity_checks={'error_type': type(exc).__name__})
        row['metadata'].update(http_status=getattr(exc,'status_code',None),content_type=getattr(exc,'content_type',''),retry_after=getattr(exc,'retry_after',''),failure_stage=getattr(exc,'stage','article_request'),
                               failure_category=(failure_category(str(exc),exc.status_code,url) if getattr(exc,'status_code',None)
                                  else 'NETWORK_ERROR' if re.search(r'连接|DNS|timeout|connection|network',str(exc),re.I) else 'PARSE_FAILED'))
    row['metadata'].setdefault('provider','public_url')
    row['metadata'].setdefault('content_storage_allowed',bool(store_content))
    row['metadata']['permission_state']=('ACCESS_RESTRICTED' if row['integrity_status']=='ACCESS_RESTRICTED'
        else 'USER_AUTHORIZED_LOCAL_STORAGE' if store_content else 'METADATA_ONLY')
    return row if store_content else _metadata_only(row)


def import_file(filename: str, data: bytes, url: str = '', store_content: bool = True) -> dict:
    if len(data) > MAX_BYTES:
        raise AcquisitionError('导入文件超过 12MB 上限')
    suffix = Path(filename).suffix.lower()
    if suffix not in ('.html', '.htm', '.md', '.markdown', '.txt', '.pdf'):
        raise AcquisitionError('仅支持 HTML、Markdown、TXT 和 PDF')
    title = Path(filename).stem
    if suffix == '.pdf':
        from pypdf import PdfReader
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise AcquisitionError('加密 PDF 需要用户先合法解密后导入')
            pages = [page.extract_text() or '' for page in reader.pages]
            text = '\n\n'.join(pages)
            row = parse_document(text, url, 'manual', 'text', title)
            images = sum(len(page.images) for page in reader.pages)
            row['integrity_checks'].update(pdf_pages=len(pages), pdf_text_pages=sum(bool(p.strip()) for p in pages), pdf_images=images)
            if any(not p.strip() for p in pages):
                row.update(integrity_status='PARTIAL_CONTENT', analysis_allowed=False)
                row['integrity_checks']['all_pdf_pages_have_text'] = False
            elif images and row['analysis_allowed']:
                row['assets'] = [{'type': 'pdf_image', 'url': '', 'verified': False, 'reason': 'PDF 内嵌图片尚未解析'} for _ in range(images)]
                row['integrity_status'] = 'TEXT_COMPLETE_ASSETS_PARTIAL'
        except AcquisitionError:
            raise
        except Exception as exc:
            raise AcquisitionError('PDF 解析失败：' + type(exc).__name__) from exc
    else:
        try:
            text = data.decode('utf-8-sig')
        except UnicodeDecodeError:
            try:
                text = data.decode('gb18030')
            except UnicodeDecodeError as exc:
                raise AcquisitionError('文件编码无法识别；请导出为 UTF-8') from exc
        if suffix in ('.html', '.htm'):
            kind = 'wechat' if 'id="js_content"' in text or "id='js_content'" in text else 'manual'
            row = parse_document(text, url, kind, 'html', title='')
            if not row['title']:
                row['title'] = title
        else:
            row = parse_document(text, url, 'manual', 'markdown', title)
    row['source_kind'] = 'manual'
    row['metadata'].update(imported_filename=Path(filename).name, provider='manual_import', content_storage_allowed=store_content,
                           privacy='local_only', completeness_scope='provided_file_not_live_original')
    return row if store_content else _metadata_only(row)


def discover(query: str, account: str = '', limit: int = 10) -> list[dict]:
    """Public search returns leads, never full-text success or account identity proof."""
    query = str(query).strip()
    if not query or len(query) > 500:
        raise AcquisitionError('搜索关键词应为 1–500 个字符')
    limit = max(1, min(int(limit), 50))
    phrase = ' '.join(x for x in (query, account, 'site:mp.weixin.qq.com/s') if x)
    search_url = 'https://www.bing.com/search?' + urlencode({'q': phrase, 'format': 'rss'})
    try:
        raw = fetch_public(search_url, max_bytes=2 * 1024 * 1024)
        root = ET.fromstring(raw['body'])
    except Exception as exc:
        if getattr(exc,'channel_state','') in ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED'):raise
        raise DiscoveryUnavailable('公开公众号搜索暂不可用：' + str(exc)) from exc
    results = []
    seen = set()
    for item in root.findall('.//item'):
        link = (item.findtext('link') or '').strip()
        p = urlsplit(link)
        if p.scheme == 'https' and p.hostname == 'mp.weixin.qq.com' and p.path.startswith('/s') and link not in seen:
            seen.add(link)
            results.append({'url': link, 'title': item.findtext('title') or '', 'source_kind': 'wechat',
                            'provider': 'bing_public_rss', 'integrity_status': 'TITLE_ONLY',
                            'account_name_hint': account, 'account_identity_verified': False})
        if len(results) >= limit:
            break
    if not results:
        raise DiscoveryUnavailable('公开索引未返回可验证的微信原文链接；这不代表目标账号没有发布文章。可提交原文链接或配置授权订阅源。')
    return results


class PublicWeChatProvider:
    name = 'public_wechat'
    def acquire(self, url, store_content=True):
        return acquire_url(url, 'wechat', store_content)


class OfficialWebsiteProvider:
    name = 'official_website'
    def acquire(self, url, store_content=True):
        return acquire_url(url, 'official', store_content)
