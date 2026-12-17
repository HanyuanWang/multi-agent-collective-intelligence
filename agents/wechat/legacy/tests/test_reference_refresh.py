"""Isolated refresh boundary tests; fixtures never enter the production store."""
import json,sys,unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock,patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_reference_refresh as refresh
from wi_reference_access import ReferenceError
from wi_wechat_agent_kit import KitError

CLIENT={'client_id':'fixture-client','refresh_daily_limit':10}
PARAMS={'query':'isolated fixture query','limit':2}
URL='https://mp.weixin.qq.com/s/abcdefghijklmno'
OWNER={'job_id':'fixture-job','client_id':CLIENT['client_id'],'request_id':'fixture-request','query':PARAMS['query'],'topics':[]}

class Transaction:
    def __init__(self,old=None,count=0):self.old=old;self.count=count;self.calls=[];self.out=None
    def __enter__(self):return self
    def __exit__(self,*exc):return False
    def execute(self,sql,args=()):
        self.calls.append((sql,args))
        if 'SELECT id,status,payload' in sql:self.out=self.old
        elif 'SELECT count(*) n' in sql:self.out={'n':self.count}
        else:self.out=None
        return self
    def fetchone(self):return self.out

class JobBoundaryTests(unittest.TestCase):
    def test_new_job_quota_and_creation_share_transaction(self):
        tx=Transaction()
        with patch.object(refresh.db,'connection',return_value=tx),patch.object(refresh,'consume_refresh_budget') as quota:
            result=refresh.create_refresh_job(CLIENT,'fixture-request',PARAMS)
        quota.assert_called_once_with(CLIENT,conn=tx)
        inserts=[c for c in tx.calls if c[0].startswith('INSERT')]
        self.assertEqual(len(inserts),2)
        self.assertIn('max_attempts',inserts[0][0]);self.assertIn("2,'article_search'",inserts[0][0])
        self.assertEqual(result['new_articles'],0);self.assertTrue(result['result_pending'])
    def test_identical_job_reuses_without_spending_refresh_budget(self):
        params,_=refresh._parameters(PARAMS)
        tx=Transaction({'id':'existing-fixture','status':'queued','payload':{'parameters_sha256':refresh._hash(params)}})
        with patch.object(refresh.db,'connection',return_value=tx),patch.object(refresh,'consume_refresh_budget') as quota:
            result=refresh.create_refresh_job(CLIENT,'fixture-request',PARAMS)
        quota.assert_not_called();self.assertTrue(result['reused']);self.assertEqual(result['job_id'],'existing-fixture')
    def test_explicit_key_collision_fails_without_spending(self):
        tx=Transaction({'id':'fixture','status':'queued','payload':{'parameters_sha256':'different'}})
        with patch.object(refresh.db,'connection',return_value=tx),patch.object(refresh,'consume_refresh_budget') as quota:
            with self.assertRaises(ReferenceError) as caught:refresh.create_refresh_job(CLIENT,'fixture-request',{**PARAMS,'idempotency_key':'fixture-key'})
        self.assertEqual(caught.exception.code,'IDEMPOTENCY_CONFLICT');quota.assert_not_called()
    def test_three_pending_jobs_block_without_budget_write(self):
        tx=Transaction(count=3)
        with patch.object(refresh.db,'connection',return_value=tx),patch.object(refresh,'consume_refresh_budget') as quota:
            with self.assertRaises(ReferenceError) as caught:refresh.create_refresh_job(CLIENT,'fixture-request',PARAMS)
        self.assertEqual(caught.exception.status,429);quota.assert_not_called()
        self.assertFalse(any(c[0].startswith('INSERT') for c in tx.calls))
    def test_job_read_joins_current_owner_and_hides_other_jobs(self):
        with patch.object(refresh.db,'one',return_value=None) as one:
            with self.assertRaises(ReferenceError) as caught:refresh.get_job(CLIENT,'foreign-job')
        self.assertEqual(caught.exception.status,404)
        self.assertIn('r.client_id=%s',one.call_args.args[0]);self.assertEqual(one.call_args.args[1],('foreign-job',CLIENT['client_id']))
    def test_job_read_hides_raw_tool_checkpoint(self):
        row={'job_id':'fixture','checkpoint':{'search_response':{'raw':'fixture'},'read_response':{'body':'fixture'},'phase':'FINISHED'}}
        with patch.object(refresh.db,'one',return_value=row):result=refresh.get_job(CLIENT,'fixture')
        self.assertEqual(result['checkpoint'],{'phase':'FINISHED'})
    def test_invalid_bounds_fail_before_db(self):
        with patch.object(refresh.db,'connection') as connection:
            for changes in [{'limit':21},{'limit':True},{'query':''},{'start_date':'bad'},{'start_date':'2026-01-01','end_date':'2025-01-01'}]:
                with self.subTest(changes=changes),self.assertRaises(ReferenceError):refresh.create_refresh_job(CLIENT,'fixture',{**PARAMS,**changes})
        connection.assert_not_called()

class LocalResumeTests(unittest.TestCase):
    def job(self,kind='reference_refresh'):
        return {'id':'fixture-job','kind':kind,'status':'running','paused':False,'channel_id':'article_search','payload':{'client_id':CLIENT['client_id'],'channel_id':'article_search'}}
    def test_saved_database_response_routes_each_kind_locally_without_mutation(self):
        for kind,key in (('reference_refresh','search_response'),('reference_read','read_response'),('reference_feed_sync','sync_response')):
            job=self.job(kind);row={'client_id':CLIENT['client_id'],'status':'running','paused':False,'checkpoint':{key:{'success':True}}}
            with self.subTest(kind=kind),patch.object(refresh.db,'one',return_value=row):result=refresh.prepare_local_resume(job)
            self.assertEqual(result['payload']['channel_id'],'local_processing');self.assertEqual(job['payload']['channel_id'],'article_search')
    def test_no_database_receipt_or_foreign_owner_keeps_network_guard(self):
        job=self.job()
        for row in (None,{'client_id':CLIENT['client_id'],'status':'running','paused':False,'checkpoint':{}},{'client_id':'other','status':'running','paused':False,'checkpoint':{'search_response':{'success':True}}}):
            with self.subTest(row=row),patch.object(refresh.db,'one',return_value=row):self.assertIs(refresh.prepare_local_resume(job),job)
    def test_finished_replay_allowed_but_user_pause_never_changed(self):
        job=self.job();row={'client_id':CLIENT['client_id'],'status':'running','paused':False,'checkpoint':{'phase':'FINISHED','result':{'saved':True}}}
        with patch.object(refresh.db,'one',return_value=row):self.assertEqual(refresh.prepare_local_resume(job)['channel_id'],'local_processing')
        row['paused']=True
        with patch.object(refresh.db,'one',return_value=row):self.assertIs(refresh.prepare_local_resume(job),job)
        job['status']='auth_required'
        with patch.object(refresh.db,'one') as read:self.assertIs(refresh.prepare_local_resume(job),job)
        read.assert_not_called()

class ExecutionBoundaryTests(unittest.TestCase):
    def context(self,checkpoint,db_one=None,db_rows=None):
        stack=ExitStack();state=dict(checkpoint)
        stack.enter_context(patch.object(refresh,'_state',side_effect=lambda jid:(OWNER,dict(state))))
        stack.enter_context(patch.object(refresh,'_checkpoint',side_effect=lambda jid,p:state.update(p)))
        stack.enter_context(patch.object(refresh.db,'one',side_effect=db_one or (lambda *a:None)))
        stack.enter_context(patch.object(refresh.db,'rows',side_effect=db_rows or (lambda *a:[])))
        return stack,state
    def test_database_lookup_canonicalizes_long_url_and_checks_aliases(self):
        url='https://mp.weixin.qq.com/s?__biz=fixture&mid=123&idx=1&sn=fixture'
        with patch.object(refresh.db,'rows',return_value=[]) as rows:refresh._stored_articles([url])
        sql,args=rows.call_args.args
        self.assertIn('article_aliases',sql)
        self.assertEqual(args[0],['https://mp.weixin.qq.com/s?__biz=fixture&idx=1&mid=123&sn=fixture'])
        self.assertEqual(args[0],args[1])
    def test_finished_refresh_reuses_without_calling_search(self):
        with self.context({'phase':'FINISHED','result':{'fixture':'saved'}})[0],patch('wi_wechat_agent_kit.search_wechat_articles') as search:
            result=refresh.run_refresh({'id':'fixture-job','payload':PARAMS})
        search.assert_not_called();self.assertEqual(result,{'fixture':'saved'})
    def test_interrupted_ingestion_reuses_receipt_and_source_hash(self):
        response={'articles':[{'title':'fixture','original_url':URL,'url':URL,'summary':'fixture'}],'receipt':{'kind':'isolated-fixture'},'network_requested':True}
        cp={'campaign_id':'fixture-campaign','shard_id':'fixture-shard','search_response':response,'existing_article_ids':[]}
        def one(sql,args):
            if 'article_search_shards' in sql:return {'id':'fixture-shard','campaign_id':'fixture-campaign'}
            if 'article_search_observations' in sql:return {'id':'fixture-observation','evidence_hash':'fixture-hash'}
            return None
        stack,state=self.context(cp,one)
        with stack,patch('wi_wechat_agent_kit.search_wechat_articles') as search,patch('wi_article_search.save_search_results',return_value={'search_observation_id':'replayed-fixture'}) as save:
            result=refresh.run_refresh({'id':'fixture-job','payload':PARAMS})
        search.assert_not_called();proof=save.call_args.kwargs['proof']
        self.assertTrue(proof['execution_reused']);self.assertFalse(proof['actual_search']);self.assertEqual(proof['source_observation_hash'],'fixture-hash')
        self.assertFalse(save.call_args.kwargs['enqueue_bodies']);self.assertEqual(state['phase'],'FINISHED')
        self.assertEqual(result['new_articles'],0)
    def test_complete_body_cache_avoids_upstream_read(self):
        stack,state=self.context({},db_rows=lambda *a:[{'id':'fixture-article','analysis_allowed':True,'integrity_status':'FULL_VERIFIED'}])
        with stack,patch('wi_wechat_agent_kit.read_wechat_article') as read:
            result=refresh.run_read({'id':'fixture-job','payload':{'url':URL}})
        read.assert_not_called();self.assertTrue(result['cache_hit']);self.assertEqual(result['network_requests'],0)
    def test_upstream_inner_html_saved_as_partial_never_complete(self):
        # Real upstream response SHAPE, deliberately synthetic text isolated by db mocks.
        article={'original_url':URL,'title':'isolated fixture','body_html':'<p>Isolated article paragraph with enough words for extraction.</p><p>Second isolated paragraph containing useful content.</p>',
                 'body_markdown':'','publisher':'fixture','author':None,'published_at':None,'acquisition_method':'wechat_agent_kit_cli','completeness_note':'not independently checked'}
        response={'success':True,'article':article,'receipt':{'kind':'isolated-fixture'}}
        stack,state=self.context({'read_response':response})
        with stack,patch('wi_wechat_agent_kit.read_wechat_article') as read,patch.object(refresh.db,'save_article',return_value={'id':'fixture-article','version':1,'integrity_status':'PARTIAL_CONTENT'}) as save,patch('wi_industry_store.enqueue_article',return_value={'id':'fixture-index'}):
            result=refresh.run_read({'id':'fixture-job','payload':{'url':URL}})
        read.assert_not_called();document=save.call_args.args[0]
        self.assertGreaterEqual(len(document['paragraphs']),2);self.assertEqual(document['integrity_status'],'PARTIAL_CONTENT');self.assertFalse(document['analysis_allowed'])
        self.assertFalse(document['metadata']['body_complete']);self.assertTrue(document['metadata']['synthetic_container_for_parsing_only'])
        self.assertFalse(document['integrity_checks']['full_body_independently_checked']);self.assertEqual(result['new_complete_bodies'],0)
        self.assertEqual(state['phase'],'FINISHED')
    def test_tool_access_page_not_saved_as_article(self):
        article={'original_url':URL,'title':'fixture','body_html':'<p>访问过于频繁，请完成安全验证</p>','body_markdown':''}
        stack,_=self.context({'read_response':{'article':article}})
        with stack,patch.object(refresh.db,'save_article') as save:
            with self.assertRaises(ValueError):refresh.run_read({'id':'fixture-job','payload':{'url':URL}})
        save.assert_not_called()
    def test_revoked_client_cannot_issue_new_external_requests(self):
        for client in (None,{'active':False,'scopes':['refresh']},{'active':True,'scopes':['read']}):
            with self.subTest(client=client),patch.object(refresh.db,'one',return_value=client):
                with self.assertRaises(ReferenceError) as caught:refresh._authorize_external(OWNER)
                self.assertEqual(caught.exception.code,'REFRESH_AUTHORIZATION_REVOKED');self.assertTrue(caught.exception.stop_requests)
    def test_allowed_refresh_client_passes_worker_authorization(self):
        with patch.object(refresh.db,'one',return_value={'active':True,'scopes':['refresh'],'expires_at':None}):refresh._authorize_external(OWNER)
    def test_kit_error_has_no_infinite_retry(self):
        error=KitError('FIXTURE','isolated failure',{'kind':'isolated-fixture'})
        with patch.object(refresh,'_checkpoint') as cp:refresh._failure('fixture-job',error)
        self.assertTrue(error.stop_requests);self.assertEqual(cp.call_args.args[1]['last_error_type'],'KitError')
    def test_redirect_discovery_url_never_read_as_original(self):
        stack,_=self.context({})
        with stack,patch('wi_wechat_agent_kit.read_wechat_article') as read:
            with self.assertRaises(ValueError):refresh.run_read({'id':'fixture-job','payload':{'url':'https://weixin.sogou.com/link?url=fixture'}})
        read.assert_not_called()

if __name__=='__main__':unittest.main()
