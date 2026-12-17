"""Use the user's existing WeRead web session; never expose session values.

Login remains in the existing local WeRead runtime. This adapter does not alter
legacy databases, credentials, request holds, or account settings. A failed
authenticated request stops subsequent background requests until investigated.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = Path(__file__).parent / 'runtime' / 'weread'
LOGIN_URL = 'http://127.0.0.1:18771/settings#login'
CATEGORIES = {
    'auth_expired': '微信读书会话需要重新登录',
    'rate_limited': '微信读书限制请求频率，已停止采集',
    'verification_required': '微信读书要求用户完成验证，已停止采集',
    'access_restricted': '微信读书访问受限，已停止采集',
    'access_denied': '微信读书拒绝访问，已停止采集',
    'response_format_error': '微信读书返回格式异常，已停止采集',
    'network_error': '微信读书网络请求失败',
    'parse_error': '微信读书返回的文章结构无法解析',
    'unknown': '微信读书采集需要检查运行状态',
    'not_configured': '请先在本机微信读书页面扫码登录',
}
GLOBAL_HOLDS = {'auth_expired', 'rate_limited', 'verification_required', 'access_restricted', 'access_denied'}


class WeReadUnavailable(RuntimeError):
    def __init__(self, category='unknown',diagnostic=None,retry_at=None,admission_blocked=False):
        self.category = category if category in CATEGORIES else 'unknown'
        self.stop_requests = self.category!='network_error'
        self.channel_id='weread'
        self.channel_state=('RATE_LIMITED' if self.category=='rate_limited' else
                            'AUTH_REQUIRED' if self.category in ('auth_expired','verification_required','access_restricted','access_denied','not_configured') else '')
        if self.channel_state:self.business_state='BLOCKED'
        self.diagnostic=public_response(diagnostic or {})
        self.retry_at=retry_at
        self.admission_blocked=admission_blocked
        self.next_allowed_condition=('按实际服务端Retry-After到期后有限复验；缺少有效时间时暂停' if self.channel_state=='RATE_LIMITED' else
                                     '本人完成官方验证或提供此通道合法有效授权后，实际复验成功才恢复')
        super().__init__(CATEGORIES[self.category])


def _runtime():
    for path in (ROOT / '.local-deps', ROOT / 'integrations/ai_info_agent/src'):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    from ai_info_agent import wechat_runtime
    return wechat_runtime


def _read(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8-sig'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    temporary.replace(path)


def _category(hold):
    category = (hold.get('diagnostic') or {}).get('category') or hold.get('category', '')
    return category if category in CATEGORIES else ('unknown' if hold.get('active') else '')


def _hold_fingerprint(hold):
    return hashlib.sha256(json.dumps(hold, sort_keys=True, default=str).encode()).hexdigest()


def _hold_retry_at(hold):
    from wi_channels import _time,retry_deadline
    diagnostic=hold.get('diagnostic') or {}
    deadline=_time(hold.get('retry_at'))
    observed=_time(diagnostic.get('observed_at') or hold.get('observed_at'))
    return deadline or (retry_deadline(diagnostic.get('retry_after_seconds'),observed) if observed else None)


def _rate_elapsed(hold):
    deadline=_hold_retry_at(hold) if hold.get('active') and _category(hold)=='rate_limited' else None
    return bool(deadline and deadline<=datetime.now(timezone.utc))


def _hold_error(hold):
    return WeReadUnavailable(_category(hold),diagnostic=hold.get('diagnostic'),
                            retry_at=_hold_retry_at(hold),admission_blocked=True)


def _refresh_auth_hold(runtime, local):
    if local.get('active') and _category(local) == 'auth_expired':
        try:
            credentials = runtime.CredentialStore(runtime.DATA / 'credentials.json').status()
            observed = datetime.fromisoformat(local['observed_at']).timestamp()
            if credentials.get('web_ready') and int(credentials.get('updated_at', 0)) > observed:
                local = {'active': False, 'cleared_by': 'newer_persisted_login'}
                _write(STATE / 'request_pause.json', local)
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return local


def _route_success(action, hold_fingerprint):
    local=_read(STATE/'request_pause.json')
    if _rate_elapsed(local):
        _write(STATE/'request_pause.json',{**local,'active':False,'cleared_by':'normal_request_success_after_server_retry_deadline',
                                        'cleared_at':datetime.now(timezone.utc).isoformat()})
    observations=_read(STATE/'successful_routes.json')
    observations[action]=datetime.now(timezone.utc).isoformat()
    _write(STATE/'successful_routes.json',observations)
    holds = _read(STATE / 'route_holds.json')
    if holds.get(action, {}).get('active'):
        holds[action] = {**holds[action], 'active': False, 'cleared_by': 'successful_same_route',
                         'cleared_at': datetime.now(timezone.utc).isoformat()}
        _write(STATE / 'route_holds.json', holds)
    if not hold_fingerprint:
        return
    routes = _read(STATE / 'verified_routes.json')
    routes[action + ':' + hold_fingerprint] = datetime.now(timezone.utc).isoformat()
    _write(STATE / 'verified_routes.json', routes)


def _wait_interval():
    """A shared timestamp also bounds requests from separately created clients."""
    previous = _read(STATE / 'last_request.json').get('timestamp', 0)
    try:
        delay = min(3.0, max(0.0, 3.0 - (time.time() - float(previous))))
    except (ValueError, TypeError):
        delay = 0
    if delay:
        time.sleep(delay)
    _write(STATE / 'last_request.json', {'timestamp': time.time()})


def _consume_budget():
    from wi_runtime import consume_public_request
    consume_public_request('weread',host='weread.qq.com')


def status():
    """A credentials-present result is not a successful live login assertion."""
    try:
        runtime = _runtime()
        credentials = runtime.CredentialStore(runtime.DATA / 'credentials.json').status()
        old_hold = _read(runtime.DATA / 'request_pause.json')
        local_hold = _refresh_auth_hold(runtime, _read(STATE / 'request_pause.json'))
        verified = _read(STATE / 'verified_routes.json')
        fingerprint = _hold_fingerprint(old_hold)
        recovered = (old_hold.get('active') and _category(old_hold) == 'response_format_error'
                     and (old_hold.get('diagnostic') or {}).get('endpoint') == '/web/mp/articles'
                     and ('body:' + fingerprint in verified or 'latest:' + fingerprint in verified))
        ready = bool(credentials.get('web_ready') and not local_hold.get('active') and (not old_hold.get('active') or recovered))
        return {
            'ready': ready,
            'paused': bool((old_hold.get('active') and not recovered) or local_hold.get('active')),
            'diagnostic': ('最新文章与正文已接通；历史目录仍待验证' if ready and old_hold.get('active') else CATEGORIES.get(_category(local_hold) or _category(old_hold), '')),
            'configured': bool(credentials.get('configured')),
            'web_ready': bool(credentials.get('web_ready')),
            'login_required': not bool(credentials.get('web_ready')) or _category(local_hold) == 'auth_expired',
            'requests_paused': bool(old_hold.get('active') or local_hold.get('active')),
            'legacy_pause_active': bool(old_hold.get('active')),
            'legacy_pause_category': _category(old_hold),
            'local_pause_active': bool(local_hold.get('active')),
            'local_pause_category': _category(local_hold),
            'history_verified': False, 'history_route_reachable': bool(
                ('history:' + fingerprint in verified or 'history' in _read(STATE/'successful_routes.json'))
                and not _read(STATE/'route_holds.json').get('history',{}).get('active')),
            'history_route_hold': _read(STATE / 'route_holds.json').get('history', {}), 'login_url': LOGIN_URL,
            'last_success': _read(STATE / 'last_success.json'),
        }
    except Exception:
        return {'configured': False, 'web_ready': False, 'login_required': True,
                'requests_paused': False, 'history_verified': False,
                'login_url': LOGIN_URL, 'adapter_available': False}


def _guard(runtime, action, manual_probe=False):
    local = _refresh_auth_hold(runtime, _read(STATE / 'request_pause.json'))
    old = _read(runtime.DATA / 'request_pause.json')
    if local.get('active') and not _rate_elapsed(local):
        raise _hold_error(local)
    endpoint_hold = _read(STATE / 'route_holds.json').get(action, {})
    if endpoint_hold.get('active'):
        if not manual_probe:
            raise _hold_error(endpoint_hold)
        # One explicit recheck per login revision, never a retry loop or access
        # control bypass. Global auth/risk holds were already checked above.
        revision = runtime.CredentialStore(runtime.DATA / 'credentials.json').status().get('updated_at', 0)
        check_key = 'endpoint:' + action + ':session:' + str(int(revision or 0))
        probes = _read(STATE / 'manual_probes.json')
        if check_key in probes:
            raise WeReadUnavailable(_category(endpoint_hold))
        probes[check_key] = datetime.now(timezone.utc).isoformat()
        _write(STATE / 'manual_probes.json', probes)
    if not old.get('active'):
        return ''
    if _rate_elapsed(old):
        # The persistent channel budget gate grants one leased normal probe.
        # An absent/invalid server deadline never reaches this branch.
        return _hold_fingerprint(old)
    # The user may explicitly probe a different normal reading route after a
    # historical HTTP500/parser error. This does not clear that old failure and
    # never permits probing through captcha, risk, auth, or rate-limit holds.
    diagnostic = old.get('diagnostic') or {}
    eligible = (action in {'latest', 'body', 'history'}
                and _category(old) == 'response_format_error'
                and diagnostic.get('endpoint') == '/web/mp/articles')
    if eligible:
        fingerprint = _hold_fingerprint(old)
        key = action + ':' + fingerprint
        if key in _read(STATE / 'verified_routes.json'):
            return fingerprint
        probes = _read(STATE / 'manual_probes.json')
        # A newly persisted login can repair an expired body session while the
        # unrelated historical listing failure remains unchanged. Only the
        # non-secret login revision joins the hold hash in the probe identity.
        session_revision = runtime.CredentialStore(runtime.DATA / 'credentials.json').status().get('updated_at', 0)
        probe_key = key + ':session:' + str(int(session_revision or 0))
        if manual_probe is True and probe_key not in probes:
            probes[probe_key] = datetime.now(timezone.utc).isoformat()
            _write(STATE / 'manual_probes.json', probes)
            return fingerprint
    raise _hold_error(old)


def _credentials(runtime):
    try:
        record = runtime.CredentialStore(runtime.DATA / 'credentials.json').get_record()
        if not record.web_ready:
            raise WeReadUnavailable('not_configured')
        return record
    except WeReadUnavailable:
        raise
    except Exception:
        raise WeReadUnavailable('not_configured') from None


def _failure(category, action=None,diagnostic=None):
    category = category if category in CATEGORIES else 'unknown'
    if category=='network_error':
        raise WeReadUnavailable(category,diagnostic=diagnostic)
    previous=_read(STATE/'request_pause.json')
    if diagnostic is None and _category(previous)==category:diagnostic=previous.get('diagnostic')
    value = {'active': True, 'category': category,
             'observed_at':(diagnostic or {}).get('observed_at') or datetime.now(timezone.utc).isoformat()}
    if diagnostic:value['diagnostic']=public_response(diagnostic)
    deadline=_hold_retry_at(value) if category=='rate_limited' else None
    if deadline:value['retry_at']=deadline.isoformat()
    if action and category not in GLOBAL_HOLDS:
        holds = _read(STATE / 'route_holds.json')
        holds[action] = value
        _write(STATE / 'route_holds.json', holds)
    else:
        _write(STATE / 'request_pause.json', value)
    raise WeReadUnavailable(category,diagnostic=diagnostic,retry_at=deadline)


def _diagnostic(diagnostic):
    diagnostic=public_response(diagnostic)
    category = diagnostic.get('category')
    if category and category not in ('ok','network_error'):
        action = 'history' if diagnostic.get('endpoint') == '/web/mp/articles' else 'latest'
        value = {'active': True, 'category': category if category in CATEGORIES else 'unknown',
                 'observed_at': diagnostic.get('observed_at') or datetime.now(timezone.utc).isoformat(),
                 'endpoint': diagnostic.get('endpoint', ''),'diagnostic':diagnostic}
        deadline=_hold_retry_at(value) if category=='rate_limited' else None
        if deadline:value['retry_at']=deadline.isoformat()
        if category in GLOBAL_HOLDS:
            _write(STATE / 'request_pause.json', value)
        else:
            holds = _read(STATE / 'route_holds.json')
            holds[action] = value
            _write(STATE / 'route_holds.json', holds)
    # Only an actual transport response is HTTP evidence. Existing local holds
    # and a credentials-present status are not new requests or successful reads.
    if diagnostic.get('http_status') is not None:
        from wi_channels import record_http_result
        try:
            record_http_result('weread',diagnostic['http_status'],diagnostic.get('content_type',''),
                platform_code=diagnostic.get('platform_code'),retry_after=diagnostic.get('retry_after_seconds'),
                category='' if category=='ok' else category or '',observed_at=diagnostic.get('observed_at'),
                evidence={'endpoint':diagnostic.get('endpoint',''),'observed_at':diagnostic.get('observed_at'),
                          'request_sent':True,'retry_after_seconds':diagnostic.get('retry_after_seconds')})
        except Exception as exc:
            # Do not erase a real local security hold if the DB is temporarily
            # unavailable. The next sync imports this credential-free evidence.
            _write(STATE/'channel_evidence_pending.json',{'diagnostic':diagnostic,'persist_error_type':type(exc).__name__})


def _client(runtime, record):
    client = runtime.WeReadWebClient(record, timeout=25, min_interval=3)
    client.session.close()
    client.session = runtime.TencentSession()
    client._configure_session()
    client.request_budget = 1
    client.diagnostic_sink = _diagnostic
    return client


def _safe_article(row):
    stamp = int(getattr(row, 'publish_at', 0) or 0)
    return {'review_id': row.review_id, 'book_id': row.book_id, 'title': row.title,
            'url': row.url or '', 'publisher': getattr(row, 'author', '') or '',
            'published_at': datetime.fromtimestamp(stamp, timezone.utc).isoformat() if stamp else None}


def public_response(payload):
    """Keep listing evidence; remove credential/private transport keys recursively."""
    if isinstance(payload, dict):
        return {str(k): public_response(v) for k,v in payload.items()
                if not re.search(r'token|cookie|authorization|api.?key|ticket|skey|password|device.?id|^(?:vid|readerInfo|userInfo)$|(?:user|reader)[_-]?vid$', str(k), re.I)}
    if isinstance(payload, list): return [public_response(v) for v in payload]
    if payload is None or isinstance(payload, (str,int,float,bool)): return payload
    return str(payload)


def _listing_evidence(book_id, offset, count, latest, payload=None, diagnostic=None):
    root=STATE.parent/'history'
    root.mkdir(parents=True,exist_ok=True)
    document={'observed_at':datetime.now(timezone.utc).isoformat(),
        'provider':'weread_authenticated','endpoint':'/api/mp/cover' if latest else '/web/mp/articles',
        'request':{'book_id':book_id,'offset':offset,'count':count,'latest':latest},
        'response':public_response(payload) if payload is not None else None,
        'diagnostic':public_response(diagnostic or {}),'coverage_guarantee':'unknown'}
    path=root/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
    raw=json.dumps(document,ensure_ascii=False,indent=2).encode('utf-8')
    path.write_bytes(raw)
    return {'path':str(path),'sha256':hashlib.sha256(raw).hexdigest(),'document':document}


def list_articles(book_id, offset=0, count=20, latest=False, manual_probe=False, _verification_recheck=False):
    """Fetch one persistent-worker page. Offset counts review groups, not items.

    latest=True selects the separately documented latest-cover route and reports
    that scope explicitly. It must never be presented as full account history.
    """
    if not re.fullmatch(r'MP_WXS_\d{3,24}', str(book_id)):
        raise ValueError('需要有效的微信公众号书籍标识 MP_WXS_数字')
    offset, count = max(0, int(offset)), max(1, min(int(count), 100))
    runtime = _runtime()
    if _verification_recheck:
        # Invoked only after a separate explicit user attestation. This is one
        # normal API request to see whether the user-settled restriction lifted;
        # it neither solves a CAPTCHA nor disables the recorded hold in advance.
        existing=_read(STATE/'request_pause.json')
        if _category(existing)!='verification_required':
            raise WeReadUnavailable(_category(existing) or 'unknown')
        hold_fingerprint=_hold_fingerprint(_read(runtime.DATA/'request_pause.json'))
    else:
        hold_fingerprint = _guard(runtime, 'latest' if latest else 'history', manual_probe)
    record = _credentials(runtime)
    client = _client(runtime, record)
    action='latest' if latest else 'history'
    try:
        with runtime.operation_lock():
            _wait_interval()
            _consume_budget()
            if latest:
                rows = [client.get_latest_article_cover(book_id)]
                payload = getattr(rows[0], 'raw', None) or {'articles':[_safe_article(rows[0])]}
                next_offset, has_more = 0, False
            else:
                payload = client.get_articles_page(book_id, offset=offset, count=count)
                groups = payload.get('reviews') if isinstance(payload.get('reviews'),list) else payload.get('data')
                if not isinstance(groups, list):
                    return _failure('parse_error',action)
                rows = runtime.parse_articles_payload(payload, book_id)
                if groups and not rows:
                    return _failure('parse_error',action)
                next_offset = offset + len(groups)
                has_more = bool(groups)
        evidence=_listing_evidence(book_id,offset,count,latest,payload)
        result = {'articles': [_safe_article(row) for row in rows],
                  'next_offset': next_offset, 'has_more': has_more,
                  'coverage': 'latest_only' if latest else 'history_page',
                  'history_complete': False,
                  'directory_end_observed': bool(not latest and not has_more),
                  'end_basis':'provider_empty_page' if not latest and not has_more else '',
                  'coverage_guarantee':'unknown','raw_response':public_response(payload),
                  'response_evidence':evidence}
        _write(STATE / 'last_success.json', {'operation': 'latest' if latest else 'history',
               'observed_at': datetime.now(timezone.utc).isoformat()})
        _route_success('latest' if latest else 'history', hold_fingerprint)
        if _verification_recheck:
            existing=_read(STATE/'request_pause.json')
            if _category(existing)=='verification_required':
                _write(STATE/'request_pause.json',{**existing,'active':False,
                    'cleared_by':'user_completed_verification_then_normal_history_success',
                    'cleared_at':datetime.now(timezone.utc).isoformat()})
        return result
    except WeReadUnavailable as blocked:
        if not hasattr(blocked,'response_evidence'):
            blocked.response_evidence=_listing_evidence(book_id,offset,count,latest,
                payload=locals().get('payload'),diagnostic={'category':blocked.category})
        raise
    except Exception as exc:
        if getattr(exc,'business_state','')=='PAUSED_BUDGET' or getattr(exc,'channel_state','') in ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED'): raise
        diagnostic = getattr(exc, 'diagnostic', None) or {}
        if diagnostic:_diagnostic(diagnostic)
        category = diagnostic.get('category') or ('auth_expired' if type(exc).__name__ == 'AuthExpiredError' else 'network_error')
        evidence=_listing_evidence(book_id,offset,count,latest,diagnostic=diagnostic or {'category':category,'error_type':type(exc).__name__})
        try: return _failure(category,action,diagnostic)
        except WeReadUnavailable as blocked:
            blocked.response_evidence=evidence
            raise
    finally:
        client.session.close()


def revalidate_after_user_verification(book_id, user_attested=False):
    """Exactly one ordinary request, only after the user says verification is done."""
    if user_attested is not True:
        raise ValueError('需要用户明确确认已经完成官方网页验证；未来意愿不等于已完成')
    from wi_channels import user_verification_probe
    runtime=_runtime()
    revision=hashlib.sha256(json.dumps({
        'hold':_read(STATE/'request_pause.json'),
        'login_revision':runtime.CredentialStore(runtime.DATA/'credentials.json').status().get('updated_at',0)
    },sort_keys=True).encode()).hexdigest()
    # A single ordinary recheck after explicit user completion. The channel
    # stays AUTH_REQUIRED until its actual response proves success.
    with user_verification_probe('weread',revision,user_attested=True):
        return list_articles(book_id,offset=0,count=20,latest=False,_verification_recheck=True)


def acquire(review_id, book_id='', url='', manual_probe=False):
    """Read authenticated WeRead HTML, then apply the shared strict DOM audit."""
    review_id = str(review_id).strip()
    if not re.fullmatch(r'[A-Za-z0-9_.~-]{8,256}', review_id):
        raise ValueError('微信读书文章标识无效')
    if book_id and not re.fullmatch(r'MP_WXS_\d{3,24}', str(book_id)):
        raise ValueError('微信公众号书籍标识无效')
    if book_id and not review_id.startswith(book_id+'_'):
        raise ValueError('文章标识与公众号账号不匹配，拒绝错误关联')
    if url:
        from urllib.parse import urlsplit
        parsed = urlsplit(url)
        if (parsed.scheme != 'https' or parsed.hostname != 'mp.weixin.qq.com' or parsed.port not in (None, 443)
                or parsed.username or parsed.password or not (parsed.path == '/s' or parsed.path.startswith('/s/'))):
            raise ValueError('原文地址必须为微信文章 HTTPS 链接')
    runtime = _runtime()
    hold_fingerprint = _guard(runtime, 'body', manual_probe)
    record = _credentials(runtime)
    vid = record.cookies.get('wr_vid')
    skey = record.cookies.get('wr_skey')
    transport={}
    session=runtime.TencentSession()
    if isinstance(getattr(session,'hooks',None),dict):
        def receipt(response,*args,**kwargs):
            from wi_channels import retry_deadline
            observed=datetime.now(timezone.utc)
            deadline=retry_deadline(response.headers.get('Retry-After'),observed)
            transport.update(http_status=int(response.status_code),content_type=response.headers.get('Content-Type',''),
                observed_at=observed.isoformat(),endpoint='/web/mp/content',
                retry_after_seconds=max(0,(deadline-observed).total_seconds()) if deadline else None)
            if 'json' in str(response.headers.get('Content-Type','')).lower() and len(response.content)<=65536:
                try:
                    value=response.json()
                    if isinstance(value,dict):transport['platform_code']=value.get('errCode',value.get('errcode'))
                except ValueError:pass
            return response
        session.hooks.setdefault('response',[]).append(receipt)
    reader = runtime.WeReadWebArticleReader(vid, skey, session=session, timeout=40)
    STATE.mkdir(parents=True, exist_ok=True)
    try:
        with runtime.operation_lock(), tempfile.TemporaryDirectory(prefix='read-', dir=STATE) as folder:
            _wait_interval()
            _consume_budget()
            destination = Path(folder)
            result = reader.fetch(review_id, destination)
            if result.get('stop_requests'):
                mapping = {'restricted': 'verification_required', 'rate_limited': 'rate_limited',
                           'auth_expired': 'auth_expired', 'error': 'network_error'}
                category=('verification_required' if str(transport.get('platform_code'))=='-2041' else
                          'access_restricted' if str(transport.get('platform_code'))=='-2010' else
                          'access_denied' if transport.get('http_status')==403 else
                          mapping.get(result.get('status'),'unknown'))
                diagnostic={**transport,'category':category}
                _diagnostic(diagnostic)
                return _failure(category,diagnostic=diagnostic)
            response_path = destination / 'article.html'
            if not response_path.exists():
                return _failure('parse_error')
            from wi_acquisition import parse_document
            source_url = result.get('source_url') or url or ('https://weread.qq.com/web/mp/content?reviewId=' + review_id)
            article = parse_document(response_path.read_text(encoding='utf-8'), source_url, source_kind='wechat')
            article['provider'] = 'weread_authenticated'
            article['acquisition_method'] = 'weread_web_mp_content'
            article.setdefault('metadata', {}).update({'weread_review_id': review_id,
                'weread_book_id': book_id, 'authenticated_read': True,
                'credential_values_saved': False, 'source_url_resolved': bool(result.get('source_url') or url)})
            article['metadata'].update({k:v for k,v in transport.items() if k in ('http_status','content_type','observed_at')})
            if transport:_diagnostic({**transport,'category':'ok'})
            if not article.get('title') and result.get('title'):
                article['title'] = result['title']
            if not article.get('publisher') and result.get('author'):
                article['publisher'] = result['author']
            if not article.get('published_at') and result.get('publish_at'):
                article['published_at'] = datetime.fromtimestamp(int(result['publish_at']), timezone.utc).isoformat()
            # A media-only/short response is never silently promoted by the old
            # reader's more permissive "ok" classification.
            if result.get('content_mode') != 'article_fulltext':
                article['integrity_status'] = 'PARTIAL_CONTENT' if article.get('markdown') else 'TITLE_ONLY'
                article['analysis_allowed'] = False
            article['integrity_checks']['scope'] = 'authenticated_weread_article_response'
            _write(STATE / 'last_success.json', {'operation': 'body',
                   'observed_at': datetime.now(timezone.utc).isoformat(),
                   'integrity_status': article['integrity_status']})
            if article.get('analysis_allowed'):
                _route_success('body', hold_fingerprint)
            return article
    except WeReadUnavailable:
        raise
    except Exception as exc:
        if getattr(exc,'business_state','')=='PAUSED_BUDGET' or getattr(exc,'channel_state','') in ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED'): raise
        if transport:
            category='access_restricted' if 300<=transport['http_status']<400 else 'network_error'
            diagnostic={**transport,'category':category}
            _diagnostic(diagnostic)
            return _failure(category,diagnostic=diagnostic)
        return _failure('network_error')
    finally:
        reader.close()
