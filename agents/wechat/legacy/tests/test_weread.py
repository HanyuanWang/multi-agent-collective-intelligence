"""No real sessions: route holds and body fidelity are tested with fake clients."""
import json
import sys
import tempfile
import time
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from datetime import datetime,timezone,timedelta

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import wi_weread as adapter


class WeReadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='wi-weread-test-', dir=Path(__file__).parent)
        self.root = Path(self.temp.name)
        self.state_patch = patch.object(adapter, 'STATE', self.root / 'new')
        self.state_patch.start()
        self.credential_status = {'configured': True, 'web_ready': True, 'updated_at': 0,
                                  'vid': 'DO_NOT_EXPOSE', 'token_hint': 'DO_NOT_EXPOSE'}
        self.record = SimpleNamespace(web_ready=True, cookies={'wr_vid': 'secret-vid', 'wr_skey': 'secret-key'})
        self.store = Mock()
        self.store.status.side_effect = lambda: dict(self.credential_status)
        self.store.get_record.return_value = self.record
        self.client = Mock()
        self.client.get_latest_article_cover.return_value = SimpleNamespace(review_id='valid-review-id',
            book_id='MP_WXS_123456', title='合成测试文章', url='https://mp.weixin.qq.com/s/synthetic', author='测试账号', publish_at=0)
        self.reader = Mock()
        self.runtime = SimpleNamespace(DATA=self.root / 'legacy', CredentialStore=Mock(return_value=self.store),
            operation_lock=lambda: nullcontext(), WeReadWebClient=Mock(return_value=self.client),
            TencentSession=Mock(), WeReadWebArticleReader=Mock(return_value=self.reader),
            parse_articles_payload=Mock(return_value=[self.client.get_latest_article_cover.return_value]))
        self.runtime_patch = patch.object(adapter, '_runtime', return_value=self.runtime)
        self.runtime_patch.start()
        self.interval_patch = patch.object(adapter, '_wait_interval')
        self.interval_patch.start()
        self.budget_patch = patch.object(adapter, '_consume_budget')
        self.budget_patch.start()
        self.channel_probe_patch=patch('wi_channels.user_verification_probe',return_value=nullcontext())
        self.channel_probe_patch.start()
        self.http_record_patch=patch('wi_channels.record_http_result')
        self.http_record=self.http_record_patch.start()

    def tearDown(self):
        self.runtime_patch.stop()
        self.interval_patch.stop()
        self.budget_patch.stop()
        self.channel_probe_patch.stop()
        self.http_record_patch.stop()
        self.state_patch.stop()
        self.temp.cleanup()

    def hold(self, category='response_format_error', endpoint='/web/mp/articles'):
        value = {'active': True, 'diagnostic': {'category': category, 'endpoint': endpoint}}
        adapter._write(self.runtime.DATA / 'request_pause.json', value)
        return value

    def test_status_never_exposes_credential_or_account_values(self):
        status = adapter.status()
        self.assertTrue(status['ready'])
        self.assertNotIn('DO_NOT_EXPOSE', json.dumps(status))
        self.assertNotIn('secret-', json.dumps(status))
        self.assertNotIn('vid', status)

    def test_risk_and_auth_holds_block_even_explicit_manual_probe(self):
        for category in ('verification_required', 'rate_limited', 'auth_expired', 'access_denied', 'access_restricted'):
            with self.subTest(category=category):
                self.hold(category)
                with self.assertRaises(adapter.WeReadUnavailable):
                    adapter.list_articles('MP_WXS_123456', latest=True, manual_probe=True)
        self.runtime.WeReadWebClient.assert_not_called()

    def test_manual_recovery_is_route_scoped_and_legacy_hold_unchanged(self):
        before = self.hold()
        with self.assertRaises(adapter.WeReadUnavailable):
            adapter.list_articles('MP_WXS_123456', latest=True)
        result = adapter.list_articles('MP_WXS_123456', latest=True, manual_probe=True)
        self.assertEqual(result['coverage'], 'latest_only')
        self.assertFalse(result['history_complete'])
        self.assertEqual(adapter._read(self.runtime.DATA / 'request_pause.json'), before)
        self.assertTrue(adapter.status()['ready'])
        # The now-verified normal latest route is usable without manual probes.
        adapter.list_articles('MP_WXS_123456', latest=True)
        with self.assertRaises(adapter.WeReadUnavailable):
            adapter.list_articles('MP_WXS_123456', latest=False, manual_probe=True)
        # A new risk hold must stop even the formerly verified route.
        self.hold('rate_limited')
        with self.assertRaises(adapter.WeReadUnavailable):
            adapter.list_articles('MP_WXS_123456', latest=True)

    def test_failed_manual_probe_cannot_be_repeated(self):
        self.hold()
        runtime = self.runtime
        adapter._guard(runtime, 'body', True)
        with self.assertRaises(adapter.WeReadUnavailable):
            adapter._guard(runtime, 'body', True)

    def test_new_login_allows_one_fresh_body_probe_after_expired_session(self):
        before = self.hold()
        self.credential_status['updated_at'] = 100
        adapter._guard(self.runtime, 'body', True)
        with self.assertRaises(adapter.WeReadUnavailable):
            adapter._guard(self.runtime, 'body', True)
        adapter._write(adapter.STATE / 'request_pause.json', {'active': True, 'category': 'auth_expired',
            'observed_at': adapter.datetime.fromtimestamp(200, adapter.timezone.utc).isoformat()})
        self.credential_status['updated_at'] = 300
        adapter._guard(self.runtime, 'body', True)
        with self.assertRaises(adapter.WeReadUnavailable):
            adapter._guard(self.runtime, 'body', True)
        self.assertEqual(adapter._read(self.runtime.DATA / 'request_pause.json'), before)
        # A new login cannot authorize probing through a risk-control hold.
        self.hold('verification_required')
        self.credential_status['updated_at'] = 400
        with self.assertRaises(adapter.WeReadUnavailable):
            adapter._guard(self.runtime, 'body', True)

    def test_history_offset_counts_review_groups_not_article_rows(self):
        self.client.get_articles_page.return_value = {'reviews': [{}, {}]}
        # One group may contain multiple articles; group count defines offset.
        self.runtime.parse_articles_payload.return_value *= 5
        result = adapter.list_articles('MP_WXS_123456', offset=20, count=20)
        self.assertEqual(len(result['articles']), 5)
        self.assertEqual(result['next_offset'], 22)
        self.assertTrue(result['has_more'])

    def test_empty_history_page_is_not_proof_of_complete_history(self):
        self.client.get_articles_page.return_value={'reviews':[]}
        self.runtime.parse_articles_payload.return_value=[]
        result=adapter.list_articles('MP_WXS_123456')
        self.assertTrue(result['directory_end_observed'])
        self.assertFalse(result['history_complete'])
        self.assertEqual(result['coverage_guarantee'],'unknown')
        self.assertTrue(Path(result['response_evidence']['path']).is_file())

    def test_history_format_failure_is_scoped_and_does_not_pause_healthy_body(self):
        failure=RuntimeError('synthetic response format failure')
        failure.diagnostic={'category':'response_format_error','endpoint':'/web/mp/articles'}
        self.client.get_articles_page.side_effect=failure
        with self.assertRaises(adapter.WeReadUnavailable):
            adapter.list_articles('MP_WXS_123456')
        self.assertFalse(adapter._read(adapter.STATE/'request_pause.json').get('active',False))
        self.assertTrue(adapter._read(adapter.STATE/'route_holds.json')['history']['active'])
        self.assertTrue(adapter.status()['ready'])

    def test_actual_verification_failure_pauses_all_routes(self):
        failure=RuntimeError('synthetic verification')
        failure.diagnostic={'category':'verification_required','endpoint':'/web/mp/articles','platform_code':-2041}
        self.client.get_articles_page.side_effect=failure
        with self.assertRaises(adapter.WeReadUnavailable):adapter.list_articles('MP_WXS_123456')
        with self.assertRaises(adapter.WeReadUnavailable):adapter.list_articles('MP_WXS_123456',latest=True,manual_probe=True)
        self.client.get_latest_article_cover.assert_not_called()

    def test_first_http_verification_failure_has_typed_state_and_transport_event(self):
        failure=RuntimeError('synthetic challenge')
        failure.diagnostic={'category':'verification_required','endpoint':'/web/mp/articles',
            'http_status':200,'content_type':'application/json','platform_code':-2041,
            'observed_at':datetime.now(timezone.utc).isoformat()}
        self.client.get_articles_page.side_effect=failure
        with self.assertRaises(adapter.WeReadUnavailable) as error:adapter.list_articles('MP_WXS_123456')
        self.assertEqual(error.exception.channel_state,'AUTH_REQUIRED')
        self.http_record.assert_called_once()
        self.assertEqual(self.http_record.call_args.args[:3],('weread',200,'application/json'))
        self.assertEqual(self.http_record.call_args.kwargs['platform_code'],-2041)
        self.assertEqual(adapter._read(adapter.STATE/'request_pause.json')['diagnostic']['http_status'],200)

    def test_retry_after_deadline_is_saved_from_actual_response_and_retry_is_bounded_by_budget_gate(self):
        stamp=datetime.now(timezone.utc)-timedelta(seconds=10)
        failure=RuntimeError('synthetic throttle')
        failure.diagnostic={'category':'rate_limited','endpoint':'/web/mp/articles','http_status':429,
            'content_type':'application/json','observed_at':stamp.isoformat(),'retry_after_seconds':120}
        self.client.get_articles_page.side_effect=failure
        with self.assertRaises(adapter.WeReadUnavailable) as error:adapter.list_articles('MP_WXS_123456')
        self.assertEqual(error.exception.channel_state,'RATE_LIMITED')
        self.assertEqual(error.exception.retry_at,stamp+timedelta(seconds=120))
        with self.assertRaises(adapter.WeReadUnavailable):adapter.list_articles('MP_WXS_123456',manual_probe=True)
        self.assertEqual(self.client.get_articles_page.call_count,1)

    def test_elapsed_server_rate_deadline_allows_normal_probe_without_pretending_success(self):
        stamp=datetime.now(timezone.utc)-timedelta(minutes=2)
        adapter._write(adapter.STATE/'request_pause.json',{'active':True,'category':'rate_limited',
            'observed_at':stamp.isoformat(),'diagnostic':{'observed_at':stamp.isoformat(),'retry_after_seconds':30}})
        adapter._guard(self.runtime,'history')
        self.assertTrue(adapter._read(adapter.STATE/'request_pause.json')['active'])
        self.client.get_articles_page.return_value={'reviews':[]}
        self.runtime.parse_articles_payload.return_value=[]
        adapter.list_articles('MP_WXS_123456')
        self.assertFalse(adapter._read(adapter.STATE/'request_pause.json')['active'])

    def test_network_failure_can_retry_without_creating_an_authorization_hold(self):
        self.client.get_articles_page.side_effect=RuntimeError('synthetic unavailable transport')
        with self.assertRaises(adapter.WeReadUnavailable) as error:adapter.list_articles('MP_WXS_123456')
        self.assertFalse(error.exception.stop_requests)
        self.assertEqual(error.exception.channel_state,'')
        self.assertFalse(adapter._read(adapter.STATE/'request_pause.json').get('active',False))
        self.http_record.assert_not_called()

    def test_body_http_429_keeps_actual_transport_metadata_and_retry_after(self):
        session=SimpleNamespace(hooks={'response':[]})
        self.runtime.TencentSession.return_value=session
        response=SimpleNamespace(status_code=429,headers={'Content-Type':'application/json','Retry-After':'60'},
                                 content=b'{}',json=lambda:{})
        def read(review_id,destination):
            for hook in session.hooks['response']:hook(response)
            return {'status':'rate_limited','stop_requests':True}
        self.reader.fetch.side_effect=read
        with self.assertRaises(adapter.WeReadUnavailable) as error:adapter.acquire('valid-review-id')
        self.assertEqual(error.exception.channel_state,'RATE_LIMITED')
        self.assertIsNotNone(error.exception.retry_at)
        self.http_record.assert_called_once()
        self.assertEqual(self.http_record.call_args.args[:3],('weread',429,'application/json'))

    def test_user_future_verification_intent_does_not_allow_any_request(self):
        with self.assertRaises(ValueError):adapter.revalidate_after_user_verification('MP_WXS_123456')
        with self.assertRaises(ValueError):adapter.revalidate_after_user_verification('MP_WXS_123456','will_complete')
        self.client.get_articles_page.assert_not_called()

    def test_one_explicit_completed_verification_recheck_clears_hold_only_after_success(self):
        self.hold()
        adapter._write(adapter.STATE/'request_pause.json',{'active':True,'category':'verification_required'})
        self.client.get_articles_page.return_value={'reviews':[{}]}
        result=adapter.revalidate_after_user_verification('MP_WXS_123456',True)
        self.assertEqual(self.client.get_articles_page.call_count,1)
        self.assertFalse(adapter._read(adapter.STATE/'request_pause.json')['active'])
        self.assertFalse(result['history_complete'])
        self.assertTrue(adapter.status()['history_route_reachable'])

    def test_budget_pause_never_becomes_access_hold_or_network_retry(self):
        class BudgetPaused(RuntimeError):business_state='PAUSED_BUDGET'
        adapter._consume_budget.side_effect=BudgetPaused('budget')
        with self.assertRaises(BudgetPaused):adapter.list_articles('MP_WXS_123456')
        self.client.get_articles_page.assert_not_called()
        self.assertFalse(adapter._read(adapter.STATE/'request_pause.json').get('active',False))

    def test_raw_listing_evidence_excludes_credentials_preserves_public_provider(self):
        payload={'provider':'public_wechat','reviews':[{'title':'公开文章','url':'https://mp.weixin.qq.com/s/id',
                   'accessToken':'secret-token','vid':'secret-id','headers':{'Authorization':'secret-auth','public':'ok'}}]}
        clean=adapter.public_response(payload)
        self.assertEqual(clean['provider'],'public_wechat')
        self.assertNotIn('secret-',json.dumps(clean))
        self.assertEqual(clean['reviews'][0]['title'],'公开文章')

    def test_full_body_uses_shared_integrity_and_does_not_retain_session(self):
        self.hold()
        def read(review_id, destination):
            (destination / 'article.html').write_text('<html><h1 id="activity-name">合成正文</h1><div id="js_content"><p>合成科技完成近亿元人民币A轮融资。</p><p>该合成文用于离线测试正文结构及证据定位。</p></div></html>', encoding='utf-8')
            return {'status': 'ok', 'content_mode': 'article_fulltext', 'source_url': 'https://mp.weixin.qq.com/s/synthetic'}
        self.reader.fetch.side_effect = read
        result = adapter.acquire('MP_WXS_123456_valid-review-id', 'MP_WXS_123456', manual_probe=True)
        self.assertTrue(result['analysis_allowed'])
        self.assertEqual(result['provider'], 'weread_authenticated')
        self.assertEqual(result['metadata']['weread_review_id'], 'MP_WXS_123456_valid-review-id')
        self.assertNotIn('secret-', json.dumps(result))
        self.assertFalse(list(adapter.STATE.glob('read-*')))
        # Shared body route is now verified, without unpausing history.
        adapter.acquire('MP_WXS_123456_another-review-id', 'MP_WXS_123456')

    def test_article_from_another_account_is_rejected_before_network(self):
        with self.assertRaises(ValueError):
            adapter.acquire('MP_WXS_999999_valid-review-id','MP_WXS_123456')
        self.reader.fetch.assert_not_called()

    def test_metadata_media_post_cannot_become_full_article(self):
        def read(review_id, destination):
            (destination / 'article.html').write_text('<div id="js_content"><p>合成图片帖描述。</p><p>仅用于验证不能当作全文。</p></div>', encoding='utf-8')
            return {'status': 'ok', 'content_mode': 'media_metadata'}
        self.reader.fetch.side_effect = read
        result = adapter.acquire('valid-review-id')
        self.assertFalse(result['analysis_allowed'])
        self.assertEqual(result['integrity_status'], 'PARTIAL_CONTENT')

    def test_rate_limit_stops_subsequent_background_requests(self):
        self.reader.fetch.return_value = {'status': 'rate_limited', 'stop_requests': True}
        with self.assertRaises(adapter.WeReadUnavailable):
            adapter.acquire('valid-review-id')
        with self.assertRaises(adapter.WeReadUnavailable):
            adapter.acquire('next-review-id', manual_probe=True)
        self.assertEqual(self.reader.fetch.call_count, 1)

    def test_newer_login_clears_only_own_auth_hold(self):
        now = time.time()
        adapter._write(adapter.STATE / 'request_pause.json', {'active': True, 'category': 'auth_expired',
            'observed_at': adapter.datetime.fromtimestamp(now - 10, adapter.timezone.utc).isoformat()})
        self.credential_status['updated_at'] = int(now)
        self.assertFalse(adapter.status()['local_pause_active'])
        adapter._write(adapter.STATE / 'request_pause.json', {'active': True, 'category': 'rate_limited',
            'observed_at': adapter.datetime.fromtimestamp(now - 10, adapter.timezone.utc).isoformat()})
        self.assertTrue(adapter.status()['local_pause_active'])

    def test_input_rejected_before_credentials_or_requests(self):
        for value in ('http://127.0.0.1/', 'MP_WXS_12x34', '../secrets'):
            with self.assertRaises(ValueError):
                adapter.list_articles(value)
        with self.assertRaises(ValueError):
            adapter.acquire('../../secrets')
        with self.assertRaises(ValueError):
            adapter.acquire('valid-review-id', url='https://mp.weixin.qq.com.evil.test/s/id')
        self.store.get_record.assert_not_called()


if __name__ == '__main__':
    unittest.main()
