"""Blocked WeChat authorization must not block independent article search."""
import sys,unittest,uuid
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_channels as channels
import wi_worker as worker
import wi_recovery as recovery
import wi_db as db

class ArticleRouteTests(unittest.TestCase):
    def test_partial_response_url_title_does_not_replace_real_search_title(self):
        url='https://publisher.example.test/news/ai'
        doc={'url':url,'title':url,'source_kind':'public_republication','integrity_status':'PARTIAL_CONTENT','metadata':{}}
        job={'id':'job','kind':'acquire','payload':{'url':url,'source_kind':'public_republication','title':'Actual published AI article'}}
        with patch('wi_runtime.consume_public_request'),patch('wi_acquisition.acquire_url',return_value=doc), \
             patch('wi_body_recovery.recover_embedded_pdf',side_effect=lambda article:article), \
             patch.object(worker,'save_and_extract',return_value={}) as save:
            worker.acquire(job)
        saved=save.call_args.args[0]
        self.assertEqual(saved['title'],'Actual published AI article')
        self.assertEqual(saved['metadata']['response_page_title'],url)
        self.assertEqual(saved['integrity_status'],'PARTIAL_CONTENT')

    def test_paused_account_discovery_only_enqueues_independent_search(self):
        source={'id':'source','kind':'wechat','capabilities':{'preferred_provider':'weread'}}
        job={'kind':'discover','source_id':'source','payload':{'query':'Example AI'}}
        with patch.object(worker.db,'one',side_effect=[source,{'state':'AUTH_REQUIRED'}]), \
             patch.object(worker,'queue_source_public_search',return_value={'delivery_status':'PARTIAL','request_sent':False}) as fallback, \
             patch.object(worker,'weread_list') as forbidden:
            result=worker.discover_source(job)
        fallback.assert_called_once_with(source,job);forbidden.assert_not_called()
        self.assertFalse(result['request_sent']);self.assertEqual(result['delivery_status'],'PARTIAL')

    def test_discovery_orchestrator_not_guarded_by_body_authorization(self):
        job={'id':'job','kind':'discover','source_id':'source','payload':{}}
        with patch.object(channels.db,'one',return_value={'kind':'wechat','url':'https://mp.weixin.qq.com/'}):
            self.assertEqual(channels.channel_for_job(job),'local_processing')

    def test_unmapped_article_body_does_not_depend_on_account_identity(self):
        job={'kind':'acquire','payload':{'url':'https://publisher.example.test/news/ai','source_kind':'public_republication'}}
        with patch.object(channels.db,'one',side_effect=AssertionError('No account lookup required')):
            self.assertEqual(channels.channel_for_job(job),'article_body')
            self.assertEqual(channels.scope_for_job(job),'publisher.example.test')

    def test_new_budget_cannot_avoid_existing_host_hold(self):
        job={'id':'job','kind':'acquire','payload':{'url':'https://restricted.example.test/news/ai','source_kind':'public_republication'}}
        error=channels.ChannelBlocked('article_body','AUTH_REQUIRED','Real prior restriction',host='restricted.example.test')
        with patch.object(recovery.db,'one'),patch.object(channels,'inherit_public_hold',side_effect=error):
            with self.assertRaises(channels.ChannelBlocked):recovery.channel_guard(job)

class ArticleResumeDeadlinePGTests(unittest.TestCase):
    def test_local_pacing_restores_checkpoint_only_after_its_deadline(self):
        previous=db.SCHEMA;schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=schema
        try:
            db.migrate();channels.ensure_channels()
            db.one("UPDATE collection_channels SET state='READY' WHERE channel_id='article_body' RETURNING channel_id")
            payload={'url':'https://publisher.example.test/news/ai','source_kind':'public_republication','cursor':{'page':2}}
            job=db.enqueue('acquire',payload)
            db.one("""UPDATE jobs SET status='rate_limited',channel_id='article_body',channel_scope='publisher.example.test',
                blocked_state='RATE_LIMITED',resume_after=now()+interval '1 hour' WHERE id=%s RETURNING id""",(job['id'],))
            self.assertEqual(channels.resume_eligible_jobs()['resumed'],0)
            db.one("UPDATE jobs SET resume_after=now()-interval '1 second' WHERE id=%s RETURNING id",(job['id'],))
            result=channels.resume_eligible_jobs();self.assertEqual(result['job_ids'],[job['id']])
            saved=db.one('SELECT status,payload,network_attempts FROM jobs WHERE id=%s',(job['id'],))
            self.assertEqual(saved['status'],'queued');self.assertEqual(saved['payload'],payload);self.assertEqual(saved['network_attempts'],0)
        finally:
            from psycopg import sql
            with db.connection() as conn:conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
            db.SCHEMA=previous

if __name__=='__main__':unittest.main()
