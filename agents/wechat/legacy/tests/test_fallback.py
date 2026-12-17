"""Synthetic, no-network adapter contracts; no pretend provider acceptance."""
import base64
import json
import os
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch,Mock
import httpx

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_providers as providers
import wi_fallback as fallback


def article(**extra):
    result={'url':'https://mp.weixin.qq.com/s?__biz=MTIzNDU2&mid=1&idx=1&sn=x',
      'title':'没有融资标题词的访谈','publisher':'合成账号','published_at':'2025-03-01T10:00:00+08:00',
      'html':'<h1 id="activity-name">合成访谈</h1><div id="js_content"><p>甲科技完成近亿元人民币A轮融资。</p><p>张明是甲科技的创始人，开发新型材料。</p></div>',
      'account_stable_id':'MP_WXS_123456'}
    return {**result,**extra}


class ProviderContractTests(unittest.TestCase):
    def setUp(self):
        self.state=patch('wi_providers._channel_state').start()
        self.budget=patch('wi_providers._request_budget').start()
        patch('wi_providers._authorization_probe',side_effect=lambda *args:nullcontext()).start()
        self.addCleanup(patch.stopall)

    def client(self,status=200,headers=None,body=b'{}'):
        seen=[]
        def handler(request):
            seen.append(request)
            return httpx.Response(status,headers=headers or {},content=body)
        value=httpx.Client(transport=httpx.MockTransport(handler),follow_redirects=False)
        patch('wi_providers.httpx.Client',return_value=value).start()
        return seen

    def test_redirect_never_forwards_bearer_to_another_origin(self):
        seen=self.client(302,{'location':'https://untrusted.test/','content-type':'text/html'})
        with self.assertRaises(providers.ProviderFailure):
            providers.configured_get('https://configured.test/articles','synthetic-token')
        self.assertEqual(len(seen),1)
        self.assertEqual(seen[0].url.host,'configured.test')

    def test_401_is_auth_required_without_echoing_body_or_credentials(self):
        self.client(401,{'content-type':'application/json'},b'{"error":"synthetic-secret"}')
        with self.assertRaises(providers.ProviderFailure) as caught:
            providers.configured_get('https://configured.test/articles','synthetic-secret')
        self.assertEqual(caught.exception.channel_state,'AUTH_REQUIRED')
        self.assertNotIn('synthetic-secret',str(caught.exception))
        self.assertEqual(caught.exception.response_type,'application/json')

    def test_429_honors_retry_after_and_has_no_unbounded_retry(self):
        seen=self.client(429,{'retry-after':'120','content-type':'application/json'})
        with self.assertRaises(providers.ProviderFailure) as caught:
            providers.configured_get('https://configured.test/articles')
        self.assertEqual(caught.exception.channel_state,'RATE_LIMITED')
        self.assertTrue(caught.exception.retry_at)
        self.assertEqual(len(seen),1)

    def test_remote_plaintext_is_refused_before_budget_or_network(self):
        with self.assertRaises(ValueError):providers.configured_get('http://remote.test/articles')
        self.budget.assert_not_called()

    def test_429_without_retry_after_remains_pending_allowed_retry_condition(self):
        self.client(429,{'content-type':'application/json'})
        with self.assertRaises(providers.ProviderFailure) as caught:providers.configured_get('https://configured.test/articles')
        self.assertEqual(caught.exception.channel_state,'RATE_LIMITED')
        self.assertIsNone(caught.exception.retry_at)

    def test_missing_authorization_makes_zero_provider_requests(self):
        with patch.dict(os.environ,{},clear=True),patch('wi_providers.configured_get') as fetch:
            with self.assertRaises(providers.ProviderFailure) as caught:providers.configured_page('authorized_api')
        self.assertEqual(caught.exception.channel_state,'AUTH_REQUIRED')
        fetch.assert_not_called()

    def test_explicit_provider_quota_error_is_not_platform_verification(self):
        with patch.dict(os.environ,{'WI_PROVIDER_AUTHORIZED':'1','WI_AUTHORIZED_API_URL':'https://configured.test/articles'},clear=True),patch('wi_providers.configured_get',return_value=b'{"code":"insufficient_quota"}'):
            with self.assertRaises(providers.ProviderFailure) as caught:providers.configured_page('authorized_api')
        self.assertEqual(caught.exception.channel_state,'QUOTA_EXHAUSTED')

    def test_api_page_cursor_is_retained_and_summary_is_not_fulltext(self):
        value={'articles':[article(html='',description='只有标题与摘要')],'next_cursor':'next-page','has_more':True}
        with patch.dict(os.environ,{'WI_PROVIDER_AUTHORIZED':'1','WI_AUTHORIZED_API_URL':'https://configured.test/articles'},clear=True),patch('wi_providers.configured_get',return_value=json.dumps(value).encode()):
            result=providers.configured_page('authorized_api',cursor='first')
        self.assertTrue(result['has_more']);self.assertFalse(result['directory_complete'])
        self.assertEqual(result['next_cursor'],'next-page')
        self.assertFalse(result['articles'][0]['content_available'])
        self.assertEqual(result['articles'][0]['html'],'')

    def test_repeated_cursor_stops_instead_of_infinite_pagination(self):
        value={'articles':[],'next_cursor':'same','has_more':True}
        with patch.dict(os.environ,{'WI_PROVIDER_AUTHORIZED':'1','WI_AUTHORIZED_API_URL':'https://configured.test/articles'},clear=True),patch('wi_providers.configured_get',return_value=json.dumps(value).encode()):
            with self.assertRaises(providers.ProviderFailure):providers.configured_page('authorized_api',cursor='same')

    def test_rss_description_is_metadata_and_encoded_content_is_body(self):
        raw=b'<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><item><title>one</title><link>https://mp.weixin.qq.com/s/one</link><description>summary</description></item><item><title>two</title><link>https://mp.weixin.qq.com/s/two</link><content:encoded>&lt;p&gt;body&lt;/p&gt;</content:encoded><pubDate>Tue, 03 Nov 2026 08:00:00 +0800</pubDate></item></channel></rss>'
        result=providers.rss_entries(raw)
        self.assertFalse(result[0]['content_available']);self.assertEqual(result[0]['summary'],'summary')
        self.assertTrue(result[1]['content_available']);self.assertIsNotNone(result[1]['published_at'])

    def test_rss_rejects_entity_expansion(self):
        with self.assertRaises(ValueError):providers.rss_entries(b'<!DOCTYPE x [<!ENTITY y SYSTEM "file:///secret">]><rss/>')


class ArchiveFallbackTests(unittest.TestCase):
    def setUp(self):
        self.member={'id':'member','scope_version':'scope','stable_id':'MP_WXS_123456','account_name':'合成账号','subject':'合成机构','source_id':None}
        patch('wi_fallback._member',return_value=self.member).start()
        self.batch=patch('wi_fallback.scope.record_batch',return_value={'id':'batch'}).start()
        self.directory=patch('wi_fallback.scope.record_directory_entry',return_value={'id':'directory','temporal_class':'HISTORICAL'}).start()
        self.enqueue=patch('wi_fallback.db.enqueue',return_value={'id':'bodyjob'}).start()
        self.one=patch('wi_fallback.db.one',return_value={'id':'changed'}).start()
        self.lead=patch('wi_fallback.save_lead',return_value={'id':'lead','inserted':True,'provider_observation_id':'provider-observation','observed_metadata':{'account_attribution_status':'UNVERIFIED'}}).start()
        self.addCleanup(patch.stopall)

    def test_lawful_html_archive_queues_real_local_document_with_evidence(self):
        raw=json.dumps({'articles':[article()]}).encode()
        with patch('wi_providers.configured_get') as network:
            result=fallback.import_directory_archive('member','archive.json',raw,True,'本机已有合法导出，用于本人研究')
        self.assertEqual(result['discovered'],1)
        self.assertFalse(result['directory_complete']);self.assertFalse(result['request_sent'])
        kind,payload,*_=self.enqueue.call_args.args
        self.assertEqual(kind,'document');self.assertTrue(payload['document']['analysis_allowed'])
        self.assertEqual(payload['document']['source_kind'],'manual')
        self.assertEqual(payload['document']['acquisition_method'],'manual_authorized_archive')
        self.assertFalse(payload['document']['metadata']['live_direct_wechat_fetch'])
        self.assertFalse(payload['document']['allow_model'])
        network.assert_not_called()

    def test_metadata_only_import_never_queues_network_or_retains_body(self):
        result=fallback.import_directory_archive('member','archive.json',json.dumps([article()]).encode(),False,'存储权限尚未确认')
        kind,payload,*_=self.enqueue.call_args.args
        self.assertEqual(kind,'document');self.assertEqual(payload['document']['integrity_status'],'TITLE_ONLY')
        self.assertEqual(payload['document']['html'],'');self.assertEqual(payload['document']['markdown'],'')
        self.assertFalse(payload['document']['analysis_allowed'])

    def test_wrong_account_is_saved_as_unattributed_lead_not_misattached(self):
        raw=json.dumps([article(account_stable_id='MP_WXS_999999')]).encode()
        result=fallback.import_directory_archive('member','archive.json',raw,True,'已有合法导出')
        self.assertEqual(result['discovered'],1);self.assertEqual(result['rejected_entries'],[])
        self.assertEqual(result['lead_ids'],['lead'])
        payload=self.enqueue.call_args.args[1]
        self.assertNotIn('account_id',payload);self.assertNotIn('scope_version',payload)
        self.assertEqual(payload['account_attribution_status'],'UNVERIFIED')
        self.directory.assert_not_called()

    def test_unknown_identity_is_not_guessed_from_equal_display_name(self):
        raw=json.dumps([article(url='https://mp.weixin.qq.com/s/short',account_stable_id='',review_id='')]).encode()
        result=fallback.import_directory_archive('member','archive.json',raw,True,'已有合法导出')
        self.assertEqual(result['discovered'],1);self.assertEqual(result['rejected_entries'],[])
        self.assertEqual(result['lead_ids'],['lead'])
        payload=self.enqueue.call_args.args[1]
        self.assertNotIn('account_id',payload);self.assertNotIn('scope_version',payload)
        self.assertEqual(payload['account_attribution_status'],'UNVERIFIED')

    def test_unattributed_metadata_only_never_saves_or_queues_body(self):
        raw=json.dumps([article(account_stable_id='MP_WXS_999999')]).encode()
        result=fallback.import_directory_archive('member','archive.json',raw,False,'metadata permission only')
        self.assertEqual(result['lead_ids'],['lead']);self.enqueue.assert_not_called()
        self.assertEqual(result['body_job_ids'],[])

    def test_provider_body_is_partial_local_work_and_never_original_full_verification(self):
        result=fallback._save_entries(self.member,[article()],'qovia',{'id':'batch'},True,'licensed storage')
        kind,payload,*_=self.enqueue.call_args.args
        self.assertEqual(payload['channel_id'],'local_processing')
        self.assertEqual(payload['document']['source_kind'],'authorized_feed')
        self.assertEqual(payload['document']['integrity_status'],'PARTIAL_CONTENT')
        self.assertFalse(payload['document']['analysis_allowed'])
        self.assertFalse(payload['document']['metadata']['body_complete'])

    def test_unattributed_body_does_not_keep_metadata_only_lead_role(self):
        self.lead.return_value['observed_metadata']['record_type']='ARTICLE_LEAD'
        result=fallback._save_entries(self.member,[article(account_stable_id='MP_WXS_999999')],'qovia',{'id':'batch'},True,'licensed storage')
        kind,payload,*_=self.enqueue.call_args.args
        self.assertEqual(payload['document']['metadata']['record_type'],'ARTICLE')
        self.assertNotIn('account_id',payload)
        self.assertEqual(payload['document']['metadata']['account_attribution_status'],'UNVERIFIED')

    def test_licensed_provider_page_continues_in_persistent_queue(self):
        page={'articles':[article()],'has_more':True,'next_cursor':'p2','provider_scope':'configured_api'}
        with patch('wi_fallback.providers.configured_page',return_value=page):
            result=fallback.run_fallback_job({'id':'job','payload':{'account_id':'member','scope_version':'scope','channel_id':'authorized_api','storage_authorized':True,'permission_reason':'已授权本地使用'}})
        self.assertEqual(result['delivery_status'],'PARTIAL')
        self.assertEqual(result['channel_state'],'READY')
        calls=self.enqueue.call_args_list
        self.assertEqual(calls[-1].args[0],'fallback_discover')
        self.assertEqual(calls[-1].args[1]['cursor'],'p2')
        self.assertFalse(result['directory_complete'])

    def test_permission_assertion_requires_a_recorded_basis(self):
        with self.assertRaises(ValueError):fallback.import_directory_archive('member','archive.json',b'[]',True,'')

    def test_unresolved_subject_is_not_silently_assigned_a_supplied_account(self):
        self.member['stable_id']=''
        result=fallback.import_directory_archive('member','archive.json',json.dumps([article()]).encode(),True,'已有合法导出')
        self.assertEqual(result['discovered'],1)
        self.directory.assert_not_called();self.lead.assert_called_once()


if __name__=='__main__':unittest.main()
