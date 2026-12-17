"""Authenticated, read-only loopback gateway; never imports the database store.

The HTTPS reverse proxy/tunnel must terminate at this gateway, never at the
management API. Fixed origins and internal API hosts are deployment settings;
request data never chooses them. With no fixed-origin setting, the existing
loopback Quick Tunnel continues to use its own supervisor's exact published URL.
"""
from __future__ import annotations

import base64
import csv
import ctypes
from functools import partial
import hashlib
import hmac
import html
import http.client
import ipaddress
import json
import logging
import os
import re
import secrets
import subprocess
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

UPSTREAM = 'http://127.0.0.1:18790'
COOKIE = '__Host-rt_viewer'
ITERATIONS = 600_000
ID = r'[a-f0-9]{32}'
PUBLIC_ORIGIN = re.compile(r'https://[a-z0-9]+(?:-[a-z0-9]+)*\.trycloudflare\.com\Z')
READ_PATHS = {
    '/', '/static/style.css', '/static/app.js', '/api/health',
    '/static/topic-search.js', '/api/topic-search/topics', '/api/topic-search/search',
    '/api/database-summary', '/api/research-results', '/api/papers',
    '/api/candidates', '/api/repositories', '/api/artifacts',
    '/api/model-dataset-links', '/api/paper-code-links',
    '/api/technical-routes', '/api/research-entities',
}
READ_PATTERNS = [re.compile(pattern + r'\Z') for pattern in (
    rf'/api/topic-search/papers/{ID}/similar', rf'/api/topic-search/papers/{ID}/relations',
    rf'/api/candidates/{ID}', rf'/api/artifacts/{ID}',
    rf'/api/evidence/{ID}', rf'/api/artifacts/{ID}/versions/{ID}',
    rf'/api/paper-code-links/{ID}/history', rf'/api/company-research/{ID}',
    r'/api/repositories/[1-9][0-9]{0,19}/releases',
)]


def fixed_https_origin(value):
    """Accept one administrator-configured HTTPS DNS origin, never request data."""
    if (not isinstance(value, str) or len(value) > 300 or not value.startswith('https://')
            or re.search(r'[\x00-\x20\x7f]', value)):
        raise ValueError('RT_SHARE_PUBLIC_ORIGIN must be an exact HTTPS origin')
    try:
        parsed = urlsplit(value)
        port = parsed.port
        host = parsed.hostname
    except ValueError as error:
        raise ValueError('Invalid fixed HTTPS origin') from error
    if (parsed.scheme != 'https' or not host or parsed.username is not None or parsed.password is not None
            or parsed.path or parsed.query or parsed.fragment or any(c in value for c in '*?#')
            or parsed.netloc.endswith(':')
            or len(host) > 253 or '.' not in host
            or not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label)
                       for label in host.split('.'))):
        raise ValueError('RT_SHARE_PUBLIC_ORIGIN must contain only an HTTPS DNS origin')
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError('Use an HTTPS DNS hostname for the public origin')
    if port is not None and not 1 <= port <= 65535:
        raise ValueError('Invalid public origin port')
    return 'https://' + host + (':' + str(port) if port not in (None, 443) else '')


def internal_upstream(value):
    """An explicit deployment setting; callers cannot select proxy destinations."""
    if not isinstance(value, str) or re.search(r'[\x00-\x20\x7f]', value):
        raise ValueError('Invalid RT_SHARE_UPSTREAM')
    try:
        parsed = urlsplit(value)
        valid = (parsed.scheme == 'http' and parsed.hostname in ('127.0.0.1', 'localhost', 'api')
                 and parsed.port == 18790 and parsed.username is None and parsed.password is None
                 and not parsed.path and not parsed.query and not parsed.fragment
                 and '?' not in value and '#' not in value)
    except ValueError:
        valid = False
    if not valid:
        raise ValueError('RT_SHARE_UPSTREAM must select the fixed internal api:18790 or loopback API')
    return 'http://' + parsed.hostname + ':18790'


def trusted_proxy_addresses(value):
    """Trust exact loopback/RFC1918/ULA proxy addresses, never all Internet peers."""
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ValueError('An explicit trusted proxy IP list is required')
    trusted = []
    permitted = tuple(ipaddress.ip_network(net) for net in (
        '127.0.0.0/8', '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '::1/128', 'fc00::/7'))
    for piece in value.split(','):
        piece = piece.strip()
        try:
            network = ipaddress.ip_network(piece, strict=True)
        except ValueError as error:
            raise ValueError('Trusted proxies must use exact private or loopback IPs') from error
        if (network.prefixlen != network.max_prefixlen or not any(
                network.version == allowed.version and network.subnet_of(allowed) for allowed in permitted)):
            raise ValueError('Do not trust a proxy subnet, wildcard, unspecified or public address')
        trusted.append(str(network.network_address))
    return ','.join(dict.fromkeys(trusted))


@dataclass(frozen=True)
class ShareSettings:
    runtime: Path
    session_seconds: int = 8 * 60 * 60
    login_window: int = 300
    per_client_attempts: int = 10
    global_attempts: int = 100
    max_response_bytes: int = 16 * 1024 * 1024
    configured_public_origin: str | None = None
    upstream: str = UPSTREAM

    def __post_init__(self):
        if self.configured_public_origin is not None:
            object.__setattr__(self, 'configured_public_origin', fixed_https_origin(self.configured_public_origin))
        object.__setattr__(self, 'upstream', internal_upstream(self.upstream))

    @property
    def credential_path(self):
        return self.runtime / 'private/share-login/auth.json'

    @property
    def public_url_path(self):
        return self.runtime / 'share/public-url.json'

    def public_origin(self):
        if self.configured_public_origin is not None:
            return self.configured_public_origin
        try:
            if self.public_url_path.stat().st_size > 4096:
                return None
            value = json.loads(self.public_url_path.read_text('utf-8'))['url']
            return value if isinstance(value, str) and PUBLIC_ORIGIN.fullmatch(value) else None
        except (OSError, ValueError, KeyError, TypeError):
            return None


def _protected_directory(path: Path):
    path.mkdir(parents=True, exist_ok=True)
    if os.name == 'nt':
        result = subprocess.run(['whoami', '/user', '/fo', 'csv', '/nh'],
                                capture_output=True, text=True, check=True)
        sid = next(csv.reader(result.stdout.strip().splitlines()))[1]
        if not re.fullmatch(r'S-1-(?:[0-9]+-)+[0-9]+', sid):
            raise RuntimeError('Unable to determine the current Windows SID')
        # An exact protected DACL also removes unexpected *explicit* grants on a
        # previously existing directory, unlike icacls /inheritance:r alone.
        security = ctypes.c_void_p()
        advapi = ctypes.WinDLL('advapi32', use_last_error=True)
        convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
        convert.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32,
                            ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
        convert.restype = ctypes.c_int
        set_security = advapi.SetFileSecurityW
        set_security.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p]
        set_security.restype = ctypes.c_int
        descriptor = f'D:P(A;OICI;FA;;;{sid})(A;OICI;FA;;;SY)'
        if not convert(descriptor, 1, ctypes.byref(security), None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not set_security(str(path), 0x80000004, security):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            local_free = ctypes.WinDLL('kernel32', use_last_error=True).LocalFree
            local_free.argtypes = [ctypes.c_void_p]
            local_free.restype = ctypes.c_void_p
            local_free(security)
    else:
        path.chmod(0o700)


def _password_hash(password, salt, iterations=ITERATIONS):
    return hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, iterations).hex()


def initialize_credentials(settings: ShareSettings):
    """Generate only once; return file paths, never the generated password."""
    path = settings.credential_path
    _protected_directory(path.parent)
    instructions = path.parent / 'VIEWER-CREDENTIALS.txt'
    if path.exists():
        _load_credentials(path)
        return {'created': False, 'credential_file': str(path),
                'viewer_instructions': str(instructions)}
    if instructions.exists():
        raise RuntimeError('Existing viewer instructions preserved; inspect before provisioning')
    salt, password = secrets.token_bytes(32), secrets.token_urlsafe(24)
    record = {'username': 'viewer', 'salt': base64.b64encode(salt).decode('ascii'),
              'password_hash': _password_hash(password, salt), 'iterations': ITERATIONS}
    # Files inherit the already protected directory; exclusive creation preserves history.
    with path.open('x', encoding='utf-8') as target:
        json.dump(record, target, indent=2)
    address_note = ('公开网页地址：' + settings.configured_public_origin + '。'
                    if settings.configured_public_origin else '公开网页地址见运行目录 share/public-url.json。')
    availability_note = ('服务器独立运行，访问者的个人电脑可关闭；服务器仍需保持运行和联网。'
                         if settings.configured_public_origin else
                         '临时隧道重启可能更换地址；电脑需保持联网、开机且当前用户已登录。')
    with instructions.open('x', encoding='utf-8') as target:
        target.write('科研技术库 · 只读分享登录\n\n用户名：viewer\n密码：' + password +
                     '\n\n' + address_note +
                     '\n请只把地址和此登录信息提供给允许查看的人。'
                     '\n此账户仅能查看公开科研数据库，不能修改任务或后台配置。'
                     '\n会话有效期 8 小时，分享服务重启后需重新登录。'
                     '\n' + availability_note + '\n')
    if os.name != 'nt':
        path.chmod(0o600)
        instructions.chmod(0o600)
    return {'created': True, 'credential_file': str(path),
            'viewer_instructions': str(instructions)}


def _load_credentials(path):
    if path.stat().st_size > 4096:
        raise RuntimeError('Invalid viewer credential file')
    record = json.loads(path.read_text('utf-8'))
    try:
        salt = base64.b64decode(record['salt'], validate=True)
        valid = (record['username'] == 'viewer' and len(salt) == 32 and
                 re.fullmatch(r'[a-f0-9]{64}', record['password_hash']) and
                 isinstance(record['iterations'], int) and
                 ITERATIONS <= record['iterations'] <= 2_000_000)
    except (KeyError, TypeError, ValueError):
        valid = False
    if not valid:
        raise RuntimeError('Invalid viewer credential file')
    return record, salt


class AccessState:
    def __init__(self, settings):
        self.settings = settings
        self.clock = time.monotonic
        self.sessions = OrderedDict()
        self.attempts = OrderedDict()
        self.global_logins = deque()
        self.lock = threading.Lock()

    def permit_login(self, address):
        now = self.clock()
        with self.lock:
            cutoff = now - self.settings.login_window
            while self.global_logins and self.global_logins[0] <= cutoff:
                self.global_logins.popleft()
            # An upper bound prevents attacker-controlled IPs growing memory indefinitely.
            if address not in self.attempts and len(self.attempts) >= 4096:
                self.attempts.popitem(last=False)
            attempts = self.attempts.setdefault(address, deque())
            self.attempts.move_to_end(address)
            while attempts and attempts[0] <= cutoff:
                attempts.popleft()
            if (len(attempts) >= self.settings.per_client_attempts or
                    len(self.global_logins) >= self.settings.global_attempts):
                return False
            attempts.append(now)
            self.global_logins.append(now)
            return True

    def new_session(self):
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self.lock:
            now = self.clock()
            self.sessions = OrderedDict((key, expiry) for key, expiry in self.sessions.items() if expiry > now)
            if len(self.sessions) >= 1000:
                self.sessions.popitem(last=False)
            self.sessions[digest] = now + self.settings.session_seconds
        return token

    def authorized(self, token):
        if not token or not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
            return False
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self.lock:
            expiry = self.sessions.get(digest, 0)
            if expiry <= self.clock():
                self.sessions.pop(digest, None)
                return False
            return True

    def revoke(self, token):
        if token:
            with self.lock:
                self.sessions.pop(hashlib.sha256(token.encode()).hexdigest(), None)


def _safe_next(value):
    try:
        parsed = urlsplit(value)
        if (len(value) <= 2048 and not parsed.scheme and not parsed.netloc and
                parsed.path == '/' and not any(ord(c) < 32 for c in value)):
            return value
    except ValueError:
        pass
    return '/#library'


def _login_page(next_path='/#library', message=''):
    safe_next = html.escape(_safe_next(next_path), quote=True)
    message_html = '<p class="error" role="alert">' + html.escape(message) + '</p>' if message else ''
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>登录 · 科研技术库</title><style>'
            'body{font:16px system-ui;background:#f5f7f6;color:#19332d;margin:0;padding:10vh 20px}'
            'main{max-width:360px;margin:auto;background:white;padding:32px;border-radius:16px}'
            'label{display:block;margin:20px 0 8px}input{box-sizing:border-box;width:100%;padding:12px;'
            'border:1px solid #b8c7c1;border-radius:8px;font:inherit}'
            'button{width:100%;padding:13px;margin-top:24px;background:#17634d;color:white;'
            'border:0;border-radius:8px;font:inherit;cursor:pointer}.note{font-size:14px;color:#60766c}'
            '.error{color:#a82727}</style><main><h1>科研技术库</h1>'
            '<p class="note">登录后查看同一数据库中的论文、研究成果与原文证据。</p>' + message_html +
            '<form method="post" action="/login"><input type="hidden" name="next" value="' + safe_next +
            '"><label for="username">用户名</label><input id="username" name="username" '
            'autocomplete="username" maxlength="64" required>'
            '<label for="password">密码</label><input id="password" name="password" type="password" '
            'autocomplete="current-password" maxlength="256" required>'
            '<button type="submit">登录查看</button></form>'
            '<p class="note">只读访问 · 不开放任务控制与后台配置</p></main></html>')


def _allowed_path(path):
    return path in READ_PATHS or any(pattern.fullmatch(path) for pattern in READ_PATTERNS)


def _client_key(request, settings):
    peer = request.client.host if request.client else 'unknown'
    public_origin = settings.public_origin()
    # Legacy Cloudflare localhost ingress may supply its connecting IP. Fixed
    # server origins rely on Uvicorn's exact trusted-proxy list instead; never
    # accept client-provided CF or generic forwarding headers in that mode.
    if settings.configured_public_origin is None and peer in ('127.0.0.1', '::1') and public_origin and request.headers.get('host') == urlsplit(public_origin).netloc:
        try:
            return str(ipaddress.ip_address(request.headers.get('cf-connecting-ip', '')))
        except ValueError:
            pass
    return peer


def _read_upstream(path, query, maximum, *, upstream=UPSTREAM):
    """Fixed configured internal destination; no proxies, redirects or credentials."""
    parsed = urlsplit(internal_upstream(upstream))
    connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=30)
    try:
        target = path + ('?' + urlencode(query) if query else '')
        connection.request('GET', target, headers={
            'Host': '127.0.0.1:18790', 'Accept': 'application/json,text/html,*/*',
            'Accept-Encoding': 'identity'})
        response = connection.getresponse()
        if response.status in (301, 302, 303, 307, 308):
            return response.status, b'', 'application/json'
        data = bytearray()
        deadline = time.monotonic() + 30
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError('Loopback response deadline exceeded')
            if connection.sock is not None:
                connection.sock.settimeout(max(0.1, deadline - time.monotonic()))
            chunk = response.read(min(65536, maximum - len(data) + 1))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > maximum:
                raise ValueError('Loopback response too large')
        return response.status, bytes(data), response.getheader('content-type', 'application/json')
    finally:
        connection.close()


def create_app(settings: ShareSettings, *, proxy_reader=None):
    record, salt = _load_credentials(settings.credential_path)
    access = AccessState(settings)

    app = FastAPI(title='科研技术库只读分享', docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.state.access = access
    app.state.proxy_reader = proxy_reader or partial(_read_upstream, upstream=settings.upstream)

    @app.middleware('http')
    async def perimeter(request, call_next):
        started = time.monotonic()
        raw_path = request.scope.get('raw_path', b'')
        path = request.url.path
        host = request.headers.get('host', '')
        public_origin = settings.public_origin()
        public_host = urlsplit(public_origin).netloc if public_origin else None
        local_host = host in ('127.0.0.1:18791', 'localhost:18791')
        if not local_host and host != public_host:
            response = JSONResponse({'detail': '分享地址未启用或不匹配'}, 400)
        elif (b'%' in raw_path or b'\\' in raw_path or '//' in path or
              any(part in ('.', '..') for part in path.split('/')) or
              len(request.scope.get('query_string', b'')) > 4096):
            response = JSONResponse({'detail': '请求路径或参数不合法'}, 400)
        elif not local_host and request.url.scheme != 'https':
            response = JSONResponse({'detail': '分享入口仅接受 HTTPS'}, 400)
        else:
            response = await call_next(request)
        response.headers.update({
            'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
            # Chrome can serialize a native form's Origin as null under
            # no-referrer. Keep same-origin login/logout CSRF checks strict;
            # same-origin still withholds referrers from external destinations.
            'X-Frame-Options': 'DENY', 'Referrer-Policy': 'same-origin',
            'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; "
                "base-uri 'none'; form-action 'self'",
        })
        if request.url.scheme == 'https':
            response.headers['Strict-Transport-Security'] = 'max-age=86400'
        if path in ('/login', '/logout'):
            # Deliberately omit usernames, query strings, headers, cookies and bodies.
            logging.getLogger('uvicorn.error').info(json.dumps({
                'event': 'share_auth_response', 'utc': datetime.now(timezone.utc).isoformat(),
                'method': request.method, 'path': path, 'status': response.status_code,
                'elapsed_ms': round((time.monotonic() - started) * 1000, 2)}, separators=(',', ':')))
        return response

    def authorized(request):
        return access.authorized(request.cookies.get(COOKIE))

    def same_origin(request):
        return request.headers.get('origin') == f'{request.url.scheme}://{request.headers.get("host", "")}'

    def require_login(request):
        if request.url.path.startswith('/api/'):
            return JSONResponse({'detail': '请先登录查看', 'login_url': '/login'}, 401)
        next_path = _safe_next('/' + ('?' + request.url.query if request.url.query else '') + '#library')
        return RedirectResponse('/login?' + urlencode({'next': next_path}), 303)

    @app.get('/login')
    async def login_form(request: Request):
        return HTMLResponse(_login_page(request.query_params.get('next', '/#library')))

    @app.post('/login')
    async def login(request: Request):
        if not same_origin(request):
            return JSONResponse({'detail': '登录请求来源不匹配'}, 403)
        if not access.permit_login(_client_key(request, settings)):
            return JSONResponse({'detail': '登录尝试过于频繁，请稍后重试'}, 429,
                                headers={'Retry-After': str(settings.login_window)})
        if request.headers.get('content-type', '').split(';')[0].strip() != 'application/x-www-form-urlencoded':
            return JSONResponse({'detail': '请使用登录表单'}, 415)
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 4096:
                return JSONResponse({'detail': '登录请求过大'}, 413)
        try:
            form = parse_qs(body.decode('utf-8'), keep_blank_values=True, max_num_fields=5)
            if any(len(values) != 1 for values in form.values()):
                raise ValueError('Duplicate fields')
            username = form.get('username', [''])[0]
            password = form.get('password', [''])[0]
            if len(username) > 64 or len(password) > 256:
                raise ValueError('Field too long')
        except (ValueError, UnicodeDecodeError):
            return JSONResponse({'detail': '登录表单不合法'}, 400)
        digest = await run_in_threadpool(_password_hash, password, salt, record['iterations'])
        if not (hmac.compare_digest(username.encode('utf-8'), record['username'].encode('utf-8')) and
                hmac.compare_digest(digest, record['password_hash'])):
            return HTMLResponse(_login_page(form.get('next', ['/#library'])[0], '用户名或密码不正确'), 401)
        response = RedirectResponse(_safe_next(form.get('next', ['/#library'])[0]), 303)
        response.set_cookie(COOKIE, access.new_session(), max_age=settings.session_seconds,
                            path='/', secure=True, httponly=True, samesite='strict')
        return response

    @app.post('/logout')
    async def logout(request: Request):
        if not same_origin(request):
            return JSONResponse({'detail': '退出请求来源不匹配'}, 403)
        if not authorized(request):
            return require_login(request)
        access.revoke(request.cookies.get(COOKIE))
        response = RedirectResponse('/login', 303)
        response.delete_cookie(COOKIE, path='/', secure=True, httponly=True, samesite='strict')
        return response

    @app.api_route('/{path:path}', methods=['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS', 'TRACE'])
    async def shared_read(request: Request, path: str):
        if not authorized(request):
            return require_login(request)
        if request.method != 'GET':
            return JSONResponse({'detail': '此分享入口仅允许查看'}, 405, headers={'Allow': 'GET'})
        pathname = '/' + path
        if pathname == '/api/access':
            return {'mode': 'shared', 'read_only': True, 'authenticated': True,
                    'session_seconds': settings.session_seconds, 'logout_url': '/logout'}
        if not _allowed_path(pathname):
            return JSONResponse({'detail': '此页面不属于分享范围'}, 404)
        # Exact path validation precedes URL construction. No client-supplied
        # destination, authority, authentication, cookie, or forwarding headers.
        try:
            status, body, content_type = await run_in_threadpool(app.state.proxy_reader,
                pathname, request.query_params.multi_items(), settings.max_response_bytes)
            if status in (301, 302, 303, 307, 308):
                return JSONResponse({'detail': '原服务响应了不允许的跳转'}, 502)
            if len(body) > settings.max_response_bytes:
                return JSONResponse({'detail': '结果过大，请缩小检索范围'}, 502)
            return Response(body, status_code=status, headers={'Content-Type': content_type})
        except ValueError:
            return JSONResponse({'detail': '结果过大，请缩小检索范围'}, 502)
        except (OSError, http.client.HTTPException):
            return JSONResponse({'detail': '科研服务暂时不可用，请稍后重试'}, 503)

    return app
