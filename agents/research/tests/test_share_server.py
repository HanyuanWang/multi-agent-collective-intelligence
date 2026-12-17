"""Fixed-origin/container gateway contract tests; no server or production DB."""
import base64
import json
import io
import os
import runpy
from contextlib import redirect_stdout
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(ROOT)]
import test_share_gateway as fixtures
from rt_agent.share_gateway import (COOKIE, ITERATIONS, ShareSettings, _client_key, _password_hash,
    _read_upstream, create_app, fixed_https_origin, internal_upstream, trusted_proxy_addresses)
from run_share import configuration
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

FIXED = 'https://research.example.test'


class ServerGatewayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.salt = b'r' * 32
        cls.password_hash = _password_hash(fixtures.PASSWORD, cls.salt)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='rt-server-gateway-')
        self.addCleanup(self.directory.cleanup)
        self.runtime = Path(self.directory.name)
        self.settings = ShareSettings(self.runtime, configured_public_origin=FIXED, upstream='http://api:18790')
        self.settings.credential_path.parent.mkdir(parents=True)
        self.settings.credential_path.write_text(json.dumps({
            'username': 'viewer', 'salt': base64.b64encode(self.salt).decode(),
            'password_hash': self.password_hash, 'iterations': ITERATIONS}), 'utf-8')
        self.calls = []
        self.app = create_app(self.settings, proxy_reader=lambda *args: (
            self.calls.append(args) or (200, b'{"fixture":true}', 'application/json')))
        self.client = fixtures.ASGIClient(self.app, base_url=FIXED)

    def test_fixed_origin_operates_without_quick_tunnel_state(self):
        self.assertFalse(self.settings.public_url_path.exists())
        self.assertEqual(self.settings.public_origin(), FIXED)
        self.assertEqual(self.client.get('/login').status_code, 200)
        self.assertEqual(self.client.get('/api/access').status_code, 401)
        response = self.client.post('/login', data={'username': 'viewer', 'password': fixtures.PASSWORD},
                                    headers={'Origin': FIXED})
        self.assertEqual(response.status_code, 303)
        for flag in ('Secure', 'HttpOnly', 'SameSite=strict', 'Path=/'):
            self.assertIn(flag, response.headers['set-cookie'])
        self.assertEqual(self.client.get('/api/access').json()['mode'], 'shared')
        self.assertEqual(self.client.get('/api/papers?q=fixture').status_code, 200)
        self.assertEqual(len(self.calls), 1)

    def test_fixed_origin_ignores_stale_or_tampered_tunnel_url(self):
        self.settings.public_url_path.parent.mkdir(parents=True)
        self.settings.public_url_path.write_text(json.dumps({'url': fixtures.ORIGIN}), 'utf-8')
        self.assertEqual(self.settings.public_origin(), FIXED)
        with fixtures.ASGIClient(self.app, base_url=fixtures.ORIGIN) as previous:
            self.assertEqual(previous.get('/login').status_code, 400)

    def test_configured_origin_rejects_unsafe_or_malformed_values(self):
        for value in ('http://research.example.test', 'https://research.example.test/',
            'https://research.example.test/private', 'https://research.example.test?q=1',
            'https://research.example.test?', 'https://research.example.test#',
            'https://viewer:secret@research.example.test', 'https://*.example.test',
            ' https://research.example.test', 'https://research.example.test\r\nX-Evil:x',
            'https://research.example.test:', 'https://research.example.test:0',
            'https://research.example.test:65536', 'https://research_example.test',
            'https://research.example.test.', 'https://127.0.0.1', 'https://[::1]',
            'https://localhost', 'https://research。example.test'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ShareSettings(self.runtime, configured_public_origin=value)

    def test_valid_origin_is_canonical_but_a_different_port_is_not_equivalent(self):
        self.assertEqual(fixed_https_origin('https://RESEARCH.example.test:443'), FIXED)
        self.assertEqual(fixed_https_origin(FIXED + ':8443'), FIXED + ':8443')
        for origin in (FIXED + ':8443', fixtures.ORIGIN, 'null', ''):
            with self.subTest(origin=origin):
                self.assertEqual(self.client.post('/login', data={'username': 'viewer', 'password': fixtures.PASSWORD},
                                                    headers={'Origin': origin}).status_code, 403)

    def test_custom_domain_preserves_read_only_boundary_and_logout(self):
        token = self.app.state.access.new_session()
        self.client.cookies[COOKIE] = token
        for path in ('/api/jobs', '/api/monitors', '/api/sources', '/.env', '/docs'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)
                self.assertEqual(self.client.post(path).status_code, 405)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.client.post('/logout', headers={'Origin': FIXED}).status_code, 303)
        self.assertFalse(self.app.state.access.authorized(token))
        self.assertEqual(self.client.get('/api/access').status_code, 401)

    def test_internal_upstream_is_only_explicit_approved_api_not_a_remote_proxy(self):
        self.assertEqual(internal_upstream('http://api:18790'), 'http://api:18790')
        for value in ('https://api:18790', 'http://api:80', 'http://external.test:18790',
            'http://169.254.169.254:18790', 'http://api:18790/private',
            'http://api:18790?', 'http://api:18790#', 'http://user:pass@api:18790',
            'http://api:18790\n', 'http://%61pi:18790'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ShareSettings(self.runtime, upstream=value)

    def test_actual_container_transport_drops_user_auth_and_rewrites_only_host(self):
        response = Mock(status=200)
        response.read.side_effect = [b'{"fixture":true}', b'']
        response.getheader.return_value = 'application/json'
        connection = Mock()
        connection.getresponse.return_value = response
        with patch('rt_agent.share_gateway.http.client.HTTPConnection', return_value=connection) as opened:
            status, body, _ = _read_upstream('/api/papers', [('q', 'fixture')], 1000, upstream='http://api:18790')
        opened.assert_called_once_with('api', 18790, timeout=30)
        connection.request.assert_called_once_with('GET', '/api/papers?q=fixture', headers={
            'Host': '127.0.0.1:18790', 'Accept': 'application/json,text/html,*/*', 'Accept-Encoding': 'identity'})
        self.assertEqual(status, 200)
        self.assertEqual(body, b'{"fixture":true}')

    def test_loopback_launcher_defaults_unchanged_and_container_requires_full_contract(self):
        settings, options = configuration({'RT_SHARE_RUNTIME': str(self.runtime)})
        self.assertIsNone(settings.configured_public_origin)
        self.assertEqual(settings.upstream, 'http://127.0.0.1:18790')
        self.assertEqual(options['host'], '127.0.0.1')
        self.assertEqual(options['forwarded_allow_ips'], '127.0.0.1')
        server_env = {'RT_SHARE_RUNTIME': str(self.runtime), 'RT_SHARE_BIND_HOST': '0.0.0.0',
            'RT_SHARE_PUBLIC_ORIGIN': FIXED, 'RT_SHARE_UPSTREAM': 'http://api:18790',
            'RT_SHARE_FORWARDED_ALLOW_IPS': '172.29.90.2/32'}
        settings, options = configuration(server_env)
        self.assertEqual(settings.public_origin(), FIXED)
        self.assertEqual(settings.upstream, 'http://api:18790')
        self.assertEqual(options['host'], '0.0.0.0')
        self.assertEqual(options['forwarded_allow_ips'], '172.29.90.2')
        for missing in ('RT_SHARE_PUBLIC_ORIGIN', 'RT_SHARE_FORWARDED_ALLOW_IPS'):
            bad = dict(server_env)
            bad.pop(missing)
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                configuration(bad)

    def test_trusted_forwarding_only_accepts_exact_private_proxy_addresses(self):
        self.assertEqual(trusted_proxy_addresses('127.0.0.1,172.29.90.2/32'), '127.0.0.1,172.29.90.2')
        for value in ('*', '0.0.0.0', '0.0.0.0/0', '172.29.90.0/28', '10.0.0.0/8',
            '8.8.8.8', 'proxy', '', '127.0.0.1,', 'http://127.0.0.1'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                trusted_proxy_addresses(value)

    def test_only_exact_proxy_can_upgrade_http_to_https(self):
        inner = ProxyHeadersMiddleware(self.app, trusted_hosts='172.29.90.2')
        def peer_app(address):
            async def app(scope, receive, send):
                copied = dict(scope, client=(address, 12345))
                await inner(copied, receive, send)
            return app
        forwarded = {'X-Forwarded-Proto': 'https', 'X-Forwarded-For': '203.0.113.20'}
        with fixtures.ASGIClient(peer_app('172.29.90.2'), base_url=FIXED.replace('https:', 'http:')) as trusted:
            self.assertEqual(trusted.get('/login', headers=forwarded).status_code, 200)
            self.assertEqual(trusted.post('/login', data={'username': 'viewer', 'password': fixtures.PASSWORD},
                headers=dict(forwarded, Origin=FIXED)).status_code, 303)
        with fixtures.ASGIClient(peer_app('172.29.90.4'), base_url=FIXED.replace('https:', 'http:')) as untrusted:
            self.assertEqual(untrusted.get('/login', headers=forwarded).status_code, 400)

    def test_fixed_server_never_uses_arbitrary_cloudflare_ip_header(self):
        scope = {'type': 'http', 'client': ('127.0.0.1', 12345), 'headers': [
            (b'host', b'research.example.test'), (b'cf-connecting-ip', b'8.8.8.8')]}
        from starlette.requests import Request
        self.assertEqual(_client_key(Request(scope), self.settings), '127.0.0.1')


    def test_new_server_credentials_describe_fixed_domain_without_changing_old_files(self):
        from rt_agent.share_gateway import initialize_credentials
        settings = ShareSettings(self.runtime / 'new-fixed', configured_public_origin=FIXED)
        with patch('rt_agent.share_gateway._protected_directory', side_effect=lambda p: p.mkdir(parents=True, exist_ok=True)):
            result = initialize_credentials(settings)
        text_path = Path(result['viewer_instructions'])
        text = text_path.read_text('utf-8')
        self.assertIn(FIXED, text)
        self.assertIn('服务器独立运行', text)
        self.assertNotIn('电脑需保持联网、开机', text)
        password = text.split('密码：', 1)[1].splitlines()[0]
        self.assertNotIn(password, json.dumps(result))
        self.assertNotIn(password, settings.credential_path.read_text('utf-8'))
        old_bytes = settings.credential_path.read_bytes(), text_path.read_bytes()
        with patch('rt_agent.share_gateway._protected_directory'):
            repeated = initialize_credentials(ShareSettings(settings.runtime, configured_public_origin='https://next.example.test'))
        self.assertFalse(repeated['created'])
        self.assertEqual(old_bytes, (settings.credential_path.read_bytes(), text_path.read_bytes()))

    def test_provisioning_cli_uses_fixed_origin_env_without_printing_password(self):
        captured = []
        def provision(settings):
            captured.append(settings)
            return {'created': False, 'credential_file': str(settings.credential_path)}
        output = io.StringIO()
        with patch.dict(os.environ, {'RT_SHARE_PUBLIC_ORIGIN': FIXED}), \
             patch.object(sys, 'argv', ['provision_share_viewer.py', '--runtime', str(self.runtime)]), \
             patch('rt_agent.share_gateway.initialize_credentials', side_effect=provision), redirect_stdout(output):
            runpy.run_path(str(ROOT / 'scripts/provision_share_viewer.py'), run_name='__main__')
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0].configured_public_origin, FIXED)
        self.assertNotIn(fixtures.PASSWORD, output.getvalue())
        self.assertEqual(json.loads(output.getvalue())['created'], False)


if __name__ == '__main__':
    unittest.main()
