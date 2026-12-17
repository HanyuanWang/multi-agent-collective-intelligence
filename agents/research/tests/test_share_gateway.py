"""Gateway boundary tests with a fake upstream; no production DB or Internet."""
import base64
import asyncio
import hashlib
import http.client
import json
import tempfile
import unittest
from http.cookies import SimpleCookie
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode, unquote, urlsplit

from rt_agent.share_gateway import (COOKIE, ITERATIONS, ShareSettings, _password_hash,
                                    create_app, initialize_credentials)

ORIGIN = 'https://sample-research-view.trycloudflare.com'
PASSWORD = 'test-only-public-fixture-password-not-a-real-credential'


class Headers(dict):
    def __getitem__(self, key):
        return super().__getitem__(key.lower())

    def __contains__(self, key):
        return super().__contains__(key.lower())

    def get(self, key, default=None):
        return super().get(key.lower(), default)


class Cookies(dict):
    def set(self, name, value, **kwargs):
        self[name] = value


class ASGIResult:
    def __init__(self, status, headers, content):
        self.status_code = status
        self.headers = Headers((key.decode().lower(), value.decode('latin-1')) for key, value in headers)
        self.content = content
        self.text = content.decode('utf-8', errors='replace')
        self.cookies = SimpleCookie()
        if 'set-cookie' in self.headers:
            self.cookies.load(self.headers['set-cookie'])

    def json(self):
        return json.loads(self.content)


class ASGIClient:
    """Small in-process ASGI request driver; deliberately no HTTPX dependency."""
    def __init__(self, app, base_url=ORIGIN, **kwargs):
        self.app, self.base_url, self.cookies = app, base_url, Cookies()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def get(self, path, **kwargs):
        return self.request('GET', path, **kwargs)

    def post(self, path, **kwargs):
        return self.request('POST', path, **kwargs)

    def request(self, method, path, *, data=None, json=None, content=None, headers=None, params=None):
        import json as json_module
        base = urlsplit(self.base_url)
        target = urlsplit(path)
        query = target.query
        if params:
            query += ('&' if query else '') + urlencode(params)
        request_headers = {'host': base.netloc}
        request_headers.update((key.lower(), value) for key, value in (headers or {}).items())
        if self.cookies and base.scheme == 'https':
            request_headers['cookie'] = '; '.join(name + '=' + value for name, value in self.cookies.items())
        if data is not None:
            body = urlencode(data).encode()
            request_headers.setdefault('content-type', 'application/x-www-form-urlencoded')
        elif json is not None:
            body = json_module.dumps(json).encode()
            request_headers.setdefault('content-type', 'application/json')
        else:
            body = content.encode() if isinstance(content, str) else content or b''
        request_headers['content-length'] = str(len(body))
        scope = {'type': 'http', 'asgi': {'version': '3.0', 'spec_version': '2.3'},
                 'http_version': '1.1', 'method': method, 'scheme': base.scheme,
                 'path': unquote(target.path), 'raw_path': target.path.encode(),
                 'query_string': query.encode(), 'root_path': '',
                 'headers': [(key.encode(), value.encode('utf-8')) for key, value in request_headers.items()],
                 'client': ('testclient', 12345), 'server': (base.hostname, base.port or 443)}

        async def execute():
            sent = []
            supplied = False
            finished = asyncio.Event()

            async def receive():
                nonlocal supplied
                if not supplied:
                    supplied = True
                    return {'type': 'http.request', 'body': body, 'more_body': False}
                await finished.wait()
                return {'type': 'http.disconnect'}

            async def send(message):
                sent.append(message)
                if message['type'] == 'http.response.body' and not message.get('more_body'):
                    finished.set()

            await self.app(scope, receive, send)
            start = next(message for message in sent if message['type'] == 'http.response.start')
            response_body = b''.join(message.get('body', b'') for message in sent if message['type'] == 'http.response.body')
            return ASGIResult(start['status'], start['headers'], response_body)

        result = asyncio.run(execute())
        for name, cookie in result.cookies.items():
            if cookie['max-age'] == '0':
                self.cookies.pop(name, None)
            else:
                self.cookies[name] = cookie.value
        return result


class ShareGatewayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.salt = b's' * 32
        cls.password_hash = _password_hash(PASSWORD, cls.salt)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='rt-share-boundary-')
        self.addCleanup(self.directory.cleanup)
        self.runtime = Path(self.directory.name)
        self.settings = ShareSettings(self.runtime)
        self.settings.credential_path.parent.mkdir(parents=True)
        self.settings.credential_path.write_text(json.dumps({
            'username': 'viewer', 'salt': base64.b64encode(self.salt).decode(),
            'password_hash': self.password_hash, 'iterations': ITERATIONS}), 'utf-8')
        self.settings.public_url_path.parent.mkdir()
        self.settings.public_url_path.write_text(json.dumps({'url': ORIGIN}), 'utf-8')
        self.calls = []
        self.upstream_status = 200
        self.upstream_content = b'{"items": [], "source": "test-fixture"}'

        def upstream(path, query, maximum):
            self.calls.append({'path': path, 'query': query, 'maximum': maximum})
            return self.upstream_status, self.upstream_content, 'application/json'

        self.app = create_app(self.settings, proxy_reader=upstream)
        self.client = self.enterContext(ASGIClient(self.app, base_url=ORIGIN, follow_redirects=False))

    def login(self, **changes):
        payload = {'username': 'viewer', 'password': PASSWORD, 'next': '/#library'}
        payload.update(changes)
        return self.client.post('/login', data=payload, headers={'Origin': ORIGIN})

    def grant_session(self):
        token = self.app.state.access.new_session()
        self.client.cookies.set(COOKIE, token, domain='sample-research-view.trycloudflare.com', path='/')
        return token

    def test_unauthenticated_cannot_read_any_data_or_assets(self):
        for path in ('/api/access', '/api/health', '/api/research-results?q=GIM',
                     '/api/artifacts/' + 'a' * 32, '/static/app.js', '/'):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertIn(response.status_code, (401, 303))
        self.assertEqual(self.calls, [])

    def test_login_secure_cookie_and_same_database_read(self):
        response = self.login(next='/?q=GIM%20AI#library')
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers['location'], '/?q=GIM%20AI#library')
        cookie = response.headers['set-cookie']
        for flag in ('Secure', 'HttpOnly', 'SameSite=strict', 'Path=/', 'Max-Age=28800'):
            self.assertIn(flag, cookie)
        self.assertNotIn('Domain=', cookie)
        self.assertEqual(self.client.get('/api/access').json()['mode'], 'shared')
        self.assertTrue(self.client.get('/api/access').json()['read_only'])
        self.assertEqual(self.client.get('/api/research-results?q=GIM').status_code, 200)
        self.assertEqual(len(self.calls), 1)

    def test_bad_password_and_unicode_username_do_not_login(self):
        for values in ({'password': 'incorrect'}, {'username': '科研访客'}):
            with self.subTest(values=values):
                response = self.login(**values)
                self.assertEqual(response.status_code, 401)
                self.assertNotIn(COOKIE, response.cookies)
        self.assertEqual(self.client.get('/api/access').status_code, 401)

    def test_login_and_logout_require_exact_origin(self):
        for origin in ('https://other.trycloudflare.com', 'null', ''):
            with self.subTest(origin=origin):
                self.assertEqual(self.client.post('/login', data={'username': 'viewer', 'password': PASSWORD},
                                                headers={'Origin': origin}).status_code, 403)
        token = self.grant_session()
        self.assertEqual(self.client.post('/logout', headers={'Origin': 'https://other.test'}).status_code, 403)
        self.assertTrue(self.app.state.access.authorized(token))

    def test_logout_revokes_session_including_a_copied_cookie(self):
        token = self.grant_session()
        self.assertEqual(self.client.post('/logout', headers={'Origin': ORIGIN}).status_code, 303)
        self.assertFalse(self.app.state.access.authorized(token))
        self.client.cookies.set(COOKIE, token, domain='sample-research-view.trycloudflare.com', path='/')
        self.assertEqual(self.client.get('/api/access').status_code, 401)

    def test_sessions_expire_and_only_token_digests_are_kept(self):
        access = self.app.state.access
        clock = [100.0]
        access.clock = lambda: clock[0]
        token = self.grant_session()
        self.assertNotIn(token, access.sessions)
        self.assertIn(hashlib.sha256(token.encode()).hexdigest(), access.sessions)
        clock[0] += 28801
        self.assertEqual(self.client.get('/api/access').status_code, 401)
        self.assertFalse(access.sessions)

    def test_session_forgery_and_restart_do_not_work(self):
        self.client.cookies.set(COOKIE, 'a' * 43, domain='sample-research-view.trycloudflare.com', path='/')
        self.assertEqual(self.client.get('/api/access').status_code, 401)
        token = self.grant_session()
        new_app = create_app(self.settings, proxy_reader=lambda *_: (200, b'{}', 'application/json'))
        self.assertFalse(new_app.state.access.authorized(token))

    def test_login_has_per_client_and_global_rate_limits(self):
        state = self.app.state.access
        for _ in range(self.settings.per_client_attempts):
            self.assertTrue(state.permit_login('same-client'))
        response = self.login()
        # TestClient's peer is a different key; exhaust it independently.
        for _ in range(self.settings.per_client_attempts - 1):
            self.assertTrue(state.permit_login('testclient'))
        response = self.login()
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers['Retry-After'], '300')
        with state.lock:
            state.attempts.clear()
            state.global_logins.clear()
        for number in range(self.settings.global_attempts):
            self.assertTrue(state.permit_login('client-' + str(number)))
        self.assertFalse(state.permit_login('another-client'))

    def test_cross_origin_host_or_plain_http_public_origin_rejected(self):
        self.assertEqual(self.client.get('/login', headers={'Host': 'evil.test'}).status_code, 400)
        with ASGIClient(self.app, base_url=ORIGIN.replace('https:', 'http:')) as plain:
            self.assertEqual(plain.get('/login').status_code, 400)
        self.assertEqual(self.calls, [])

    def test_no_active_public_origin_is_fail_closed(self):
        self.settings.public_url_path.write_text('{"url":"https://evil.test"}', 'utf-8')
        self.assertEqual(self.client.get('/login').status_code, 400)
        with ASGIClient(self.app, base_url='http://127.0.0.1:18791', follow_redirects=False) as local:
            self.assertEqual(local.get('/login').status_code, 200)

    def test_admin_endpoints_docs_and_local_files_never_proxy(self):
        self.grant_session()
        for path in ('/api/jobs', '/api/jobs/' + 'a' * 32, '/api/monitors', '/api/sources',
                     '/api/pipeline/status', '/api/history/campaigns', '/docs', '/openapi.json',
                     '/data/service/runtime.json', '/.env', '/static/../.env', '/static/private.txt'):
            with self.subTest(path=path):
                self.assertIn(self.client.get(path).status_code, (400, 404))
        self.assertEqual(self.calls, [])

    def test_all_management_methods_forbidden_after_login(self):
        self.grant_session()
        for method in ('POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS', 'TRACE', 'HEAD'):
            with self.subTest(method=method):
                response = self.client.request(method, '/api/jobs', json={'mode': 'continuous'})
                self.assertEqual(response.status_code, 405)
        self.assertEqual(self.calls, [])

    def test_encoded_traversal_id_and_destination_injection_rejected(self):
        self.grant_session()
        for path in ('/static/%2e%2e/.env', '/api/candidates/%61' + 'a' * 31,
                     '/api/artifacts/' + 'a' * 32 + '%2fversions%2f' + 'b' * 32,
                     '/api/repositories/0/releases', '/api/candidates/http://evil.test'):
            with self.subTest(path=path):
                self.assertIn(self.client.get(path).status_code, (400, 404))
        self.assertEqual(self.calls, [])

    def test_proxy_is_fixed_loopback_and_drops_auth_cookie_and_redirect(self):
        self.grant_session()
        response = self.client.get('/api/research-results?q=GIM%20AI&sort=newest',
                                   headers={'Authorization': 'Bearer viewer-secret',
                                            'X-Forwarded-For': '1.2.3.4'})
        self.assertEqual(response.status_code, 200)
        request = self.calls[-1]
        self.assertEqual(request['path'], '/api/research-results')
        self.assertEqual(dict(request['query'])['q'], 'GIM AI')
        self.assertEqual(set(request), {'path', 'query', 'maximum'})
        self.assertNotIn('set-cookie', response.headers)
        self.assertNotIn('location', response.headers)
        self.upstream_status = 302
        self.assertEqual(self.client.get('/api/health').status_code, 502)

    def test_real_readonly_detail_paths_and_static_assets_work(self):
        self.grant_session()
        for path in ('/', '/static/style.css', '/static/app.js', '/api/artifacts',
                     '/api/candidates/' + 'a' * 32, '/api/artifacts/' + 'b' * 32,
                     '/api/evidence/' + 'c' * 32,
                     '/api/artifacts/' + 'a' * 32 + '/versions/' + 'b' * 32):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)

    def test_response_size_query_size_and_login_body_are_bounded(self):
        self.grant_session()
        self.upstream_content = b'x' * (self.settings.max_response_bytes + 1)
        self.assertEqual(self.client.get('/api/artifacts').status_code, 502)
        self.assertEqual(self.client.get('/api/artifacts?q=' + 'x' * 4097).status_code, 400)
        response = self.client.post('/login', content='password=' + 'x' * 5000,
            headers={'Origin': ORIGIN, 'Content-Type': 'application/x-www-form-urlencoded'})
        self.assertEqual(response.status_code, 413)
        response = self.client.post('/login', json={'password': PASSWORD}, headers={'Origin': ORIGIN})
        self.assertEqual(response.status_code, 415)

    def test_open_redirect_and_html_injection_not_possible(self):
        response = self.client.get('/login', params={'next': 'https://evil.test/" onfocus="alert(1)'})
        self.assertNotIn('onfocus=', response.text)
        self.assertIn('value="/#library"', response.text)
        response = self.login(next='//evil.test')
        self.assertEqual(response.headers['location'], '/#library')

    def test_security_headers_present_on_login_and_errors(self):
        for response in (self.client.get('/login'), self.client.get('/api/access')):
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            self.assertEqual(response.headers['X-Frame-Options'], 'DENY')
            self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
            self.assertEqual(response.headers['Referrer-Policy'], 'same-origin')
            self.assertIn("frame-ancestors 'none'", response.headers['Content-Security-Policy'])

    def test_auth_audit_only_records_status_timing_and_fixed_path(self):
        with self.assertLogs('uvicorn.error', level='INFO') as captured:
            self.login(username='audit-private-user', password='audit-private-password',
                       next='/?q=audit-private-query#library')
        self.assertEqual(len(captured.output), 1)
        output = captured.output[0]
        for secret in ('audit-private-user', 'audit-private-password', 'audit-private-query', COOKIE):
            self.assertNotIn(secret, output)
        record = json.loads(output.split(':', 2)[2])
        self.assertEqual(set(record), {'event', 'utc', 'method', 'path', 'status', 'elapsed_ms'})
        self.assertEqual(record['path'], '/login')
        self.assertEqual(record['status'], 401)

    def test_provisioning_keeps_password_out_of_auth_and_preserves_existing(self):
        other_settings = ShareSettings(self.runtime / 'new-private-runtime')
        with patch('rt_agent.share_gateway._protected_directory', side_effect=lambda p: p.mkdir(parents=True)):
            result = initialize_credentials(other_settings)
        self.assertTrue(result['created'])
        stored = json.loads(other_settings.credential_path.read_text('utf-8'))
        instructions = Path(result['viewer_instructions']).read_text('utf-8')
        password = instructions.split('密码：', 1)[1].splitlines()[0]
        self.assertGreaterEqual(len(password), 32)
        self.assertNotIn(password, other_settings.credential_path.read_text('utf-8'))
        before = other_settings.credential_path.read_bytes()
        with patch('rt_agent.share_gateway._protected_directory'):
            second = initialize_credentials(other_settings)
        self.assertFalse(second['created'])
        self.assertEqual(before, other_settings.credential_path.read_bytes())
        self.assertNotIn(password, json.dumps(result))

    def test_actual_transport_fixed_connection_drops_env_proxy_credentials(self):
        from rt_agent.share_gateway import _read_upstream
        response = unittest.mock.Mock()
        response.status = 200
        response.read.side_effect = [b'{"fixture":true}', b'']
        response.getheader.return_value = 'application/json'
        connection = unittest.mock.Mock()
        connection.getresponse.return_value = response
        with patch('rt_agent.share_gateway.http.client.HTTPConnection', return_value=connection) as opened:
            status, body, content_type = _read_upstream('/api/research-results', [('q', 'GIM AI')], 1000)
        opened.assert_called_once_with('127.0.0.1', 18790, timeout=30)
        connection.request.assert_called_once_with('GET', '/api/research-results?q=GIM+AI', headers={
            'Host': '127.0.0.1:18790', 'Accept': 'application/json,text/html,*/*', 'Accept-Encoding': 'identity'})
        self.assertEqual(body, b'{"fixture":true}')
        self.assertEqual(status, 200)
        connection.close.assert_called_once()

    def test_supervisor_local_proxy_is_child_scoped_without_credentials(self):
        from share_host import scoped_tunnel_environment
        original = {'TEMP': 'D:/test-temp', 'SENTINEL': 'unchanged'}
        with patch('share_host.getproxies', return_value={'https': 'http://127.0.0.1:12000'}):
            scoped = scoped_tunnel_environment(original)
        self.assertEqual(scoped['HTTPS_PROXY'], 'http://127.0.0.1:12000')
        self.assertEqual(scoped['HTTP_PROXY'], 'http://127.0.0.1:12000')
        self.assertEqual(scoped['NO_PROXY'], '127.0.0.1,localhost')
        self.assertNotIn('HTTPS_PROXY', original)
        for candidate in ('http://username:secret@127.0.0.1:12000', 'http://external.test:12000',
                          'http://127.0.0.1:12001', 'https://127.0.0.1:12000'):
            with self.subTest(candidate=candidate), patch('share_host.getproxies', return_value={'https': candidate}):
                self.assertNotIn('HTTPS_PROXY', scoped_tunnel_environment(original))

    def test_tunnel_output_closes_own_pipe_and_log_and_keeps_url_history(self):
        import io
        from share_host import record_tunnel_output
        process = unittest.mock.Mock()
        process.pid = 98765
        process.stdout = io.BytesIO(('notice ' + ORIGIN + '\n').encode())
        directory = self.runtime / 'test-tunnel-status'
        directory.mkdir()
        log = (directory / 'tunnel.log').open('ab', buffering=0)
        record_tunnel_output(process, log, directory)
        self.assertTrue(log.closed)
        self.assertTrue(process.stdout.closed)
        self.assertEqual(json.loads((directory / 'public-url.json').read_text('utf-8'))['url'], ORIGIN)
        self.assertEqual(len((directory / 'url-history.jsonl').read_text('utf-8').splitlines()), 1)


if __name__ == '__main__':
    unittest.main()
