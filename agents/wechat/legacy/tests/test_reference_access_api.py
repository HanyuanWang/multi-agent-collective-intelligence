import unittest
from unittest.mock import patch,MagicMock
from fastapi import FastAPI
from fastapi.testclient import TestClient
import wi_reference_access as access
import wi_reference_api as api

CLIENT={'client_id':'unit-only-client','scopes':['search','read','refresh'],'minute_limit':30,'daily_limit':1000,'refresh_daily_limit':20}
class AccessTests(unittest.TestCase):
    def test_missing_key_denied(self):
        with self.assertRaises(access.ReferenceError) as e:access.authenticate('', 'search')
        self.assertEqual(e.exception.status,401)
    def test_revoked_key_denied(self):
        with patch.object(access.db,'one',return_value={'token_hash':access.digest('yxref_test'), 'active':False}):
            with self.assertRaises(access.ReferenceError):access.authenticate('Bearer yxref_test','search')
    def test_scope_cannot_be_promoted_by_caller(self):
        record={**CLIENT,'token_hash':access.digest('yxref_test'),'active':True,'scopes':['read']}
        with patch.object(access.db,'one',return_value=record):
            with self.assertRaises(access.ReferenceError) as e:access.authenticate('Bearer yxref_test','refresh')
        self.assertEqual(e.exception.status,403)
    def test_auth_response_never_contains_hash(self):
        record={**CLIENT,'token_hash':access.digest('yxref_test'),'active':True}
        with patch.object(access.db,'one',return_value=record):result=access.authenticate('Bearer yxref_test','search')
        self.assertNotIn('token_hash',result)
    def test_full_requires_scope_and_article_grant(self):
        with patch.object(access.db,'one',return_value={'fulltext_export_allowed':True}) as read:
            self.assertFalse(access.can_export_full(CLIENT,'a'));read.assert_not_called()
            self.assertTrue(access.can_export_full({**CLIENT,'scopes':['full']},'a'))
        with patch.object(access.db,'one',return_value=None):
            self.assertFalse(access.can_export_full({**CLIENT,'scopes':['full']},'a'))
    def test_refresh_budget_uses_callers_transaction(self):
        conn=MagicMock();conn.execute.return_value.fetchone.return_value={'used':1}
        with patch.object(access.db,'one') as own:
            access.consume_refresh_budget(CLIENT,conn=conn);own.assert_not_called()
        self.assertIn('WHERE reference_request_budgets.used<',conn.execute.call_args.args[0])
    def test_refresh_quota_refusal_is_not_success(self):
        conn=MagicMock();conn.execute.return_value.fetchone.return_value=None
        with self.assertRaises(access.ReferenceError) as e:access.consume_refresh_budget(CLIENT,conn=conn)
        self.assertEqual(e.exception.status,429)

class ApiTests(unittest.TestCase):
    def setUp(self):
        app=FastAPI();app.include_router(api.router);self.client=TestClient(app)
        self.auth=patch.object(access,'authenticate',return_value=CLIENT);self.auth.start()
        self.begin=patch.object(access,'begin_request',return_value='request-unit');self.begin.start()
        self.finish=patch.object(access,'finish_request');self.finish.start()
        self.budget=patch.object(access,'consume_budget');self.budget.start()
    def tearDown(self):patch.stopall()
    def test_invalid_dates_rejected_before_service(self):
        r=self.client.post('/api/research/wechat/search',json={'query':'AI Agent','start_date':'2026-01-02','end_date':'2025-01-01'})
        self.assertEqual(r.status_code,422)
    def test_null_query_and_oversized_page_rejected(self):
        for data in ({'query':'AI'+chr(0)+'Agent'},{'query':'AI Agent','limit':21}):
            self.assertEqual(self.client.post('/api/research/wechat/search',json=data).status_code,422)
    def test_unauthorized_returns_structured_error(self):
        with patch.object(access,'authenticate',side_effect=access.ReferenceError('AUTH_REQUIRED','key required',401)):
            r=self.client.get('/api/research/wechat/topics')
        self.assertEqual(r.status_code,401);self.assertEqual(r.json()['error']['code'],'AUTH_REQUIRED')
        self.assertEqual(r.headers['www-authenticate'],'Bearer')
    def test_fulltext_denied_before_body_read(self):
        with patch.object(access,'can_export_full',return_value=False),patch('wi_reference_retrieval.get_article') as body:
            r=self.client.get('/api/research/wechat/articles/existing?mode=full')
        self.assertEqual(r.status_code,403);body.assert_not_called()
    def test_cache_has_per_client_key_and_no_job_identity(self):
        params=api.SearchRequest(query='RSI自进化',search_mode='local').model_dump(mode='json')
        response={'results':[],'coverage_notes':[],'total_results':0}
        with patch.object(access,'corpus_watermark',return_value='same'),patch.object(access,'read_cache',return_value=response) as cache,patch.object(access,'persist_evidence',return_value=0):
            api._search(CLIENT,'r1',params);a=cache.call_args.args[0]
            api._search({**CLIENT,'client_id':'other-client'},'r2',params);b=cache.call_args.args[0]
        self.assertNotEqual(a,b)
        self.assertNotIn('request_id',response);self.assertNotIn('freshness_jobs',response)
    def test_compact_supported_results_do_not_trigger_network_fallback(self):
        params=api.SearchRequest(query='RSI自进化',search_mode='hybrid',response_mode='compact',limit=5).model_dump(mode='json')
        response={'results':[{'article_id':str(i),'evidence_items':[],'evidence_item_count':2} for i in range(5)],'coverage_notes':[],'total_results':5}
        with patch.object(access,'corpus_watermark',return_value='same'),patch.object(access,'read_cache',return_value=response),patch.object(access,'persist_evidence',return_value=0),patch('wi_reference_refresh.create_refresh_job') as refresh:
            api._search(CLIENT,'request-unit',params)
        refresh.assert_not_called()

    def test_compact_does_not_return_extracted_findings(self):
        row={'article_id':'unit-fixture','evidence_items':[{'evidence_id':'unit'}],'key_findings':['unit']}
        with patch('wi_reference_retrieval.get_article',return_value=row),patch.object(access,'persist_evidence',return_value=0):
            r=self.client.get('/api/research/wechat/articles/unit-fixture?mode=compact')
        self.assertEqual(r.status_code,200);self.assertEqual(r.json()['evidence_items'],[]);self.assertEqual(r.json()['key_findings'],[])

if __name__=='__main__':unittest.main()
