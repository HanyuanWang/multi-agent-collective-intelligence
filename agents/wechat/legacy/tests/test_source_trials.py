"""Synthetic protocol unit tests; never reported as a live provider trial."""
import json,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import nullcontext
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import httpx
import wi_source_trials as t

class ProviderTrialsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        patch.object(t,'STATE_ROOT',Path(self.tmp.name)).start()
        patch.object(t,'_provider_lock',side_effect=lambda p:nullcontext()).start()
        patch.object(t,'_check_host_holds').start()
        patch('wi_acquisition_lock.public_body_lock',side_effect=lambda u:nullcontext()).start()
        patch.dict(os.environ,{'QOVIA_KEY':'synthetic-key','WI_QOVIA_AUTHORIZED':'1','WI_QOVIA_RIGHTS_BASIS':'synthetic contract',
            'WI_QOVIA_SCOPES':'raw:wechat','WI_QOVIA_DAILY_LIMIT':'4','WI_QOVIA_DAILY_USD':'.1',
            'WI_QOVIA_CONTENT_STORAGE_AUTHORIZED':'1','WI_WECHAT_DOWNLOAD_API_URL':'http://127.0.0.1:5000',
            'WI_JASON_CACHE_AUTHORIZED':'1','WI_JASON_CACHE_RIGHTS_BASIS':'synthetic cache rights',
            'WI_JASON_CACHE_DAILY_LIMIT':'4','WI_JASON_CACHE_CONTENT_STORAGE_AUTHORIZED':'1'},clear=True).start()
        self.addCleanup(patch.stopall)
    def client(self,status=200,payload=None,headers=None,body=None):
        self.requests=[]
        def respond(req):
            self.requests.append(req)
            return httpx.Response(status,headers=headers or {'content-type':'application/json'},
                content=body if body is not None else json.dumps(payload or {'data':{},'meta':{'charged_usd':'0'}}).encode())
        c=httpx.Client(transport=httpx.MockTransport(respond))
        patch.object(t.httpx,'Client',return_value=c).start()
    def test_missing_auth_sends_no_request(self):
        with patch.dict(os.environ,{},clear=True),patch.object(t.httpx,'Client') as client:
            with self.assertRaises(t.TrialBlocked) as e:t.qovia_articles('gh_synthetic')
            self.assertEqual(e.exception.state,'AUTH_REQUIRED');client.assert_not_called()
    def test_missing_explicit_budget_stops(self):
        with patch.dict(os.environ,{'WI_QOVIA_DAILY_LIMIT':'0'}):
            self.assertEqual(t.preflight('qovia')['state'],'QUOTA_EXHAUSTED')
    def test_daily_cost_limit_is_not_bypassed(self):
        with patch.dict(os.environ,{'WI_QOVIA_DAILY_USD':'.001'}),patch.object(t.httpx,'Client') as client:
            with self.assertRaises(t.TrialBlocked):t.qovia_articles('gh_synthetic')
            client.assert_not_called()
    def test_request_and_body_permissions_are_separate(self):
        with patch.dict(os.environ,{'WI_QOVIA_CONTENT_STORAGE_AUTHORIZED':'0'}),patch.object(t.httpx,'Client') as client:
            self.assertEqual(t.preflight('qovia')['state'],'READY')
            with self.assertRaises(t.TrialBlocked):t.qovia_body('https://mp.weixin.qq.com/s/SyntheticExample')
            client.assert_not_called()
    def test_only_local_cache_endpoint_allowed(self):
        with patch.dict(os.environ,{'WI_WECHAT_DOWNLOAD_API_URL':'https://remote.invalid'}):
            self.assertEqual(t.preflight('jason_cache')['state'],'AUTH_REQUIRED')
        with self.assertRaises(ValueError):t._request('jason_cache','/api/rss/poll',{},'body')
    def test_401_persisted_hold_without_secret(self):
        self.client(401,payload={'error':{'code':'invalid_api_key','message':'synthetic-key'}})
        with self.assertRaises(t.TrialBlocked) as e:t.qovia_account_search('test')
        self.assertEqual(e.exception.state,'AUTH_REQUIRED')
        self.assertNotIn('synthetic-key',json.dumps(t._load_state('qovia')))
        with self.assertRaises(t.TrialBlocked):t.qovia_account_search('test')
        self.assertEqual(len(self.requests),1)
    def test_402_is_quota_not_captcha(self):
        self.client(402,payload={'error':{'code':'insufficient_balance'}})
        with self.assertRaises(t.TrialBlocked) as e:t.qovia_account_search('test')
        self.assertEqual(e.exception.state,'QUOTA_EXHAUSTED')
    def test_429_keeps_retry_after_and_never_retries_inline(self):
        self.client(429,headers={'content-type':'application/json','retry-after':'60'})
        with self.assertRaises(t.TrialBlocked) as e:t.qovia_account_search('test')
        self.assertEqual(e.exception.state,'RATE_LIMITED');self.assertTrue(e.exception.receipt['retry_at'])
        self.assertEqual(len(self.requests),1)
    def test_429_without_server_condition_remains_paused(self):
        self.client(429)
        with self.assertRaises(t.TrialBlocked):t.qovia_account_search('test')
        self.assertIsNone(t._load_state('qovia')['retry_at'])
    def test_redirect_is_not_followed(self):
        self.client(302,headers={'location':'https://untrusted.invalid'})
        with self.assertRaises(t.TrialBlocked):t.qovia_account_search('test')
        self.assertEqual(len(self.requests),1);self.assertEqual(self.requests[0].url.host,'api.qovia.ai')
    def test_qovia_only_documented_parameters_and_summary_never_body(self):
        self.client(payload={'data':{'items':[{'title':'T','url':'https://mp.weixin.qq.com/s/SyntheticExample','digest':'summary'}],
            'cursor':'p2','has_more':True},'meta':{'charged_usd':'.005'}})
        result=t.qovia_articles('gh_synthetic')
        self.assertEqual(dict(self.requests[0].url.params),{'mp_id':'gh_synthetic'})
        self.assertFalse(result['articles'][0]['content_available']);self.assertEqual(result['articles'][0]['html'],'')
        self.assertEqual(result['next_cursor'],'p2');self.assertFalse(result['directory_complete'])
        self.assertEqual(t._load_state('qovia')['checkpoint']['cursor'],'p2')
        self.assertEqual(len(t._load_state('qovia')['checkpoint']['unprocessed_urls']),1)
    def test_mapped_wxs_id_is_not_qovia_mp_id(self):
        with self.assertRaises(ValueError):t.qovia_articles('MP_WXS_123456')
    def test_repeated_cursor_stops(self):
        self.client(payload={'data':{'items':[],'cursor':'same','has_more':True},'meta':{'charged_usd':'0'}})
        with self.assertRaises(t.TrialBlocked) as e:t.qovia_articles('gh_test','same')
        self.assertEqual(e.exception.state,'PAGINATION_GAP')
        self.assertEqual(t._load_state('qovia')['state'],'PAGINATION_GAP')
    def test_billed_title_is_not_fullbody(self):
        self.client(payload={'data':{'title':'Title only'},'meta':{'charged_usd':'.01691'}})
        result=t.qovia_body('https://mp.weixin.qq.com/s/SyntheticExample')
        self.assertFalse(result['body_observed']);self.assertFalse(result['full_content_verified'])
    def test_qovia_hold_is_checked_before_alternate_body_request(self):
        with patch.object(t,'_check_host_holds',side_effect=t.TrialBlocked('AUTH_REQUIRED','held')),patch.object(t.httpx,'Client') as client:
            with self.assertRaises(t.TrialBlocked):t.qovia_body('https://mp.weixin.qq.com/s/SyntheticExample')
            client.assert_not_called()
    def test_jason_same_second_page_returns_gap_instead_of_skipping(self):
        items=[{'id':i,'fakeid':'fake','publish_time':1,'link':'https://mp.weixin.qq.com/s/SyntheticExample'} for i in range(200)]
        self.client(payload={'articles':items,'next_since':1})
        result=t.jason_articles('fake',0)
        self.assertEqual(result['state'],'PAGINATION_GAP');self.assertFalse(result['has_more'])
        self.assertEqual(result['next_since'],0);self.assertFalse(result['latest_20_verified'])
    def test_jason_overlapping_cursor_retains_seen_ids(self):
        items=[{'id':i,'fakeid':'fake','publish_time':100+i,'link':'https://mp.weixin.qq.com/s/SyntheticExample'} for i in range(200)]
        self.client(payload={'articles':items,'next_since':299})
        result=t.jason_articles('fake',0,seen_ids=['0'])
        self.assertEqual(result['next_since'],298);self.assertEqual(len(result['articles']),199)
    def test_jason_frontmatter_is_not_body_and_url_must_match(self):
        body=b'---\ntitle: Test\nsource_url: https://mp.weixin.qq.com/s/SyntheticExample\n---\n# Test\n\nActual stored body.'
        self.client(body=body,headers={'content-type':'text/markdown'})
        result=t.jason_body(1,'https://mp.weixin.qq.com/s/SyntheticExample')
        self.assertNotIn('source_url:',result['article']['markdown']);self.assertFalse(result['full_content_verified'])
    def test_ingest_rejects_documentation_or_fabricated_receipt(self):
        with self.assertRaises(ValueError):t.ingest_page('account',{'articles':[],'receipt':{'http_status':200}},'qovia')

if __name__=='__main__':unittest.main()
