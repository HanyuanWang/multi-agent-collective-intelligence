"""Real PostgreSQL integration checks, restricted to a fresh wi_test_* schema.

Run with the same project-local dependencies as the server. No production schema
or legacy record is read, migrated, truncated, or dropped by these tests.
"""
import copy
import hashlib
import json
import os
import sys
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT / '.local-deps'), str(PROJECT / 'wechat-intelligence')]
TEST_SCHEMA = 'wi_test_' + uuid.uuid4().hex
os.environ['WI_SCHEMA'] = TEST_SCHEMA
os.environ['WI_DISABLE_WORKER'] = '1'
import wi_db as db
import wi_worker as worker
import wi_registry as registry
import wi_acquisition as acquisition
import server
from fastapi.testclient import TestClient


def document(url='https://example.com/news/1001', text=None):
    return acquisition.parse_document(text or '# 公司融资\n\n甲科技完成近亿元融资。\n\n创始人张明开发新型机器人。',
                                      url, source_kind='manual', format='markdown')


class PersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous_schema=db.SCHEMA
        if not TEST_SCHEMA.startswith('wi_test_') or len(TEST_SCHEMA)!=40:
            raise RuntimeError('Invalid isolated test schema')
        db.SCHEMA=TEST_SCHEMA
        if db.SCHEMA != TEST_SCHEMA or not db.SCHEMA.startswith('wi_test_'):
            raise RuntimeError('Refusing tests outside a new isolated PostgreSQL schema')
        db.migrate()

    @classmethod
    def tearDownClass(cls):
        db.SCHEMA=cls.previous_schema

    def setUp(self):
        # These are exclusively records created by this integration suite.
        if db.SCHEMA != TEST_SCHEMA:
            raise RuntimeError('Isolation changed')
        with db.connection() as conn:
            conn.execute('TRUNCATE extraction_runs,people,funding_events,article_aliases,facts,companies,article_versions,articles,jobs,sources,logs RESTART IDENTITY CASCADE')
        worker.STOP.clear()

    def test_explicit_integrity_correction_preserves_original_snapshot(self):
        doc=document()
        original=db.save_article(doc)
        revised=copy.deepcopy(doc)
        revised.update(integrity_status='PARTIAL_CONTENT',analysis_allowed=False)
        revised.setdefault('metadata',{})['integrity_review']={'reason':'directory_not_article','prior_snapshot_preserved':True}
        corrected=db.save_article(revised,validation_correction=True)
        self.assertFalse(corrected['analysis_allowed'])
        self.assertEqual(corrected['version'],original['version']+1)
        old=db.one('SELECT document FROM article_versions WHERE article_id=%s AND version=%s',(original['id'],original['version']))
        self.assertTrue(old['document']['analysis_allowed'])

    def test_incremental_work_preempts_older_backfill_and_body_jobs(self):
        db.enqueue('history_backfill',{'run_kind':'historical'},'old-history')
        db.enqueue('weread_read',{'run_kind':'historical'},'old-body')
        urgent=db.enqueue('scope_incremental',{},'new-incremental')
        self.assertEqual(worker.claim()['id'],urgent['id'])

    def body_lead(self, record_type):
        import wi_article_search as search
        identity=db.uid()
        campaign=search.create_campaign('2025-01-01T00:00:00+08:00','2025-02-01T00:00:00+08:00',{'synthetic_isolated_queue_fixture':True})
        shard=search.ensure_shard(campaign['id'],'Isolated queue fixture',campaign['window_start'],campaign['window_end'],provider='isolated_queue_fixture',query='Isolated queue fixture; no public search')
        observation=db.one("INSERT INTO article_search_observations(id,shard_id,query,provider,status,results,evidence_hash,proof) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (db.uid(),shard['id'],'Isolated fixture; no search','isolated_queue_fixture','SYNTHETIC_QUEUE_FIXTURE',db.Jsonb([]),'synthetic-queue-fixture',db.Jsonb({'actual_search':False,'synthetic_isolated_queue_fixture':True})))
        return db.one("INSERT INTO article_leads(id,canonical_url,url,title,source_kind,first_observation_id,last_observation_id,metadata) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
            (identity,'https://priority.example/'+identity,'https://priority.example/'+identity,'Explicit isolated queue fixture','public_republication',observation['id'],observation['id'],db.Jsonb({'record_type':record_type,'synthetic_isolated_queue_fixture':True})))

    def test_known_article_body_precedes_older_unclassified_page(self):
        unknown=self.body_lead('UNCLASSIFIED_PAGE')
        older=db.enqueue('acquire',{'lead_id':unknown['id']},'old-unclassified-body')
        known=self.body_lead('ARTICLE_LEAD')
        article=db.enqueue('acquire',{'lead_id':known['id']},'known-article-body')
        db.one("UPDATE jobs SET created_at=created_at-interval '2 hours' WHERE id=%s RETURNING id",(older['id'],))
        self.assertEqual(worker.claim()['id'],article['id'])
        self.assertEqual(worker.claim()['id'],older['id'])

    def test_existing_article_bodies_keep_fifo_before_new_article_bodies(self):
        lead=self.body_lead('ARTICLE_LEAD')
        old=db.enqueue('acquire',{'lead_id':lead['id']},'existing-article-body')
        newer=db.enqueue('acquire',{'lead_id':lead['id']},'new-article-body')
        db.one("UPDATE jobs SET created_at=created_at-interval '1 hour' WHERE id=%s RETURNING id",(old['id'],))
        self.assertEqual(worker.claim()['id'],old['id'])
        self.assertEqual(worker.claim()['id'],newer['id'])

    def test_priority_never_claims_paused_or_future_article_bodies(self):
        lead=self.body_lead('ARTICLE_LEAD')
        paused=db.enqueue('acquire',{'lead_id':lead['id']},'paused-article-body')
        future=db.enqueue('acquire',{'lead_id':lead['id']},'future-article-body')
        db.one("UPDATE jobs SET paused=true WHERE id=%s RETURNING id",(paused['id'],))
        db.one("UPDATE jobs SET available_at=now()+interval '1 day' WHERE id=%s RETURNING id",(future['id'],))
        ready=db.enqueue('acquire',{'lead_id':self.body_lead('UNCLASSIFIED_PAGE')['id']},'ready-unclassified-body')
        self.assertEqual(worker.claim()['id'],ready['id'])
        self.assertIsNone(worker.claim())

    def test_same_body_recheck_updates_observation_time_without_inventing_version(self):
        row=db.save_article(document())
        db.one("UPDATE articles SET last_checked_at=now()-interval '14 days' WHERE id=%s RETURNING id",(row['id'],))
        again=db.save_article(document())
        current=db.one('SELECT * FROM articles WHERE id=%s',(row['id'],))
        self.assertEqual(again['version'],row['version'])
        self.assertGreater(current['last_checked_at'],row['last_checked_at'])

    def test_queue_canonical_identity_and_concurrent_deduplication(self):
        url = 'https://mp.weixin.qq.com/s?__biz=abc&mid=123&idx=1&sn=xyz'
        tracked = url + '&utm_source=test&scene=1#ignored'
        with ThreadPoolExecutor(max_workers=6) as pool:
            rows = list(pool.map(lambda i: worker.submit(tracked if i % 2 else url), range(12)))
        self.assertEqual(len({r['id'] for r in rows}), 1)
        self.assertEqual(db.one('SELECT count(*) AS n FROM jobs')['n'], 1)
        saved = rows[0]['payload']['url']
        self.assertIn('__biz=abc', saved)
        self.assertIn('mid=123', saved)
        self.assertNotIn('utm_source', saved)

    def test_claim_is_exclusive_across_connections(self):
        first = db.enqueue('extract', {'article_id': 'one'})
        second = db.enqueue('extract', {'article_id': 'two'})
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(lambda _: worker.claim(), range(2)))
        self.assertEqual({r['id'] for r in claims}, {first['id'], second['id']})
        self.assertIsNone(worker.claim())
        self.assertTrue(all(r['attempts'] == 1 and r['lease_until'] for r in claims))

    def test_expired_lease_recovers_without_losing_task(self):
        enqueued = db.enqueue('extract', {'article_id': 'one'})
        claimed = worker.claim()
        self.assertEqual(claimed['id'], enqueued['id'])
        db.one("UPDATE jobs SET lease_until=now()-interval '1 minute',worker_token='dead-worker' WHERE id=%s RETURNING id", (claimed['id'],))
        recovered = worker.claim()
        self.assertEqual(recovered['id'], claimed['id'])
        self.assertEqual(recovered['attempts'], 2)
        self.assertEqual(recovered['worker_token'], worker.WORKER_TOKEN)

    def test_expired_exhausted_task_is_not_reclaimed(self):
        job = db.enqueue('extract', {'article_id': 'one'})
        db.one("UPDATE jobs SET status='running',attempts=max_attempts,lease_until=now()-interval '1 minute' WHERE id=%s RETURNING id", (job['id'],))
        self.assertIsNone(worker.claim())
        self.assertEqual(db.one('SELECT status FROM jobs WHERE id=%s', (job['id'],))['status'], 'failed')

    def test_retry_budget_is_persistent_and_finite(self):
        item = db.enqueue('unknown_test_kind', {})
        for attempt in (1, 2, 3):
            job = worker.claim()
            self.assertEqual(job['attempts'], attempt)
            worker.run_job(job)
            row = db.one('SELECT * FROM jobs WHERE id=%s', (item['id'],))
            self.assertEqual(row['status'], 'retry_wait' if attempt < 3 else 'failed')
            db.one('UPDATE jobs SET available_at=now() WHERE id=%s RETURNING id', (item['id'],))
        self.assertIsNone(worker.claim())
        self.assertEqual(db.one('SELECT attempts FROM jobs WHERE id=%s', (item['id'],))['attempts'], 3)

    def test_failed_reread_preserves_good_article_and_versions(self):
        original = document()
        first = db.save_article(original)
        failed = {**document(), 'markdown': '', 'html': '', 'paragraphs': [],
                  'content_hash': hashlib.sha256(b'').hexdigest(),
                  'integrity_status': 'ACCESS_RESTRICTED', 'analysis_allowed': False}
        kept = db.save_article(failed)
        self.assertEqual(kept['id'], first['id'])
        self.assertEqual(kept['version'], 1)
        self.assertEqual(kept['document']['markdown'], original['markdown'])
        improved = document(text='# 公司融资\n\n甲科技完成近亿元融资。\n\n公司新增产品线。')
        latest = db.save_article(improved)
        self.assertEqual(latest['version'], 3)
        versions = db.rows('SELECT version,document FROM article_versions WHERE article_id=%s ORDER BY version', (first['id'],))
        self.assertEqual([v['version'] for v in versions], [1, 2, 3])
        self.assertEqual(versions[0]['document']['markdown'], original['markdown'])
        self.assertEqual(versions[1]['document']['integrity_status'], 'ACCESS_RESTRICTED')

    def test_article_storage_itself_canonicalizes_identity(self):
        first = db.save_article(document('https://example.com/news/1001?utm_source=one'))
        second = db.save_article(document('https://example.com/news/1001?utm_source=two#fragment'))
        self.assertEqual(first['id'], second['id'])
        self.assertEqual(db.one('SELECT count(*) AS n FROM articles')['n'], 1)

    def test_no_url_imports_are_distinct_documents(self):
        one = acquisition.import_file('first.md', '# 第一家公司\n\n甲科技完成融资。\n\n开发机器人。'.encode())
        two = acquisition.import_file('second.md', '# 第二家公司\n\n乙科技完成融资。\n\n开发芯片。'.encode())
        first, second = db.save_article(one), db.save_article(two)
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(db.one('SELECT count(*) AS n FROM articles')['n'], 2)

    def test_only_exact_quote_in_referenced_paragraph_is_saved(self):
        article = db.save_article(document())
        valid = {'track': 'startup', 'category': 'funding', 'entity_name': '甲科技',
                 'field': 'funding', 'value': {'amount_raw': '近亿元'}, 'quote': '甲科技完成近亿元融资。', 'paragraph_id': 'p2'}
        hallucinated = {**valid, 'quote': '甲科技融资十亿元。'}
        wrong_location = {**valid, 'paragraph_id': 'p3'}
        count = db.save_extraction(article, {'method': 'test-local', 'companies': [], 'facts': [valid, hallucinated, wrong_location]})
        self.assertEqual(count, 1)
        fact = db.one('SELECT * FROM facts')
        self.assertEqual(fact['quote'], valid['quote'])
        self.assertEqual(fact['article_version'], 1)
        self.assertEqual(db.save_extraction(article, {'method': 'test-local', 'facts': [valid]}), 0)

    def test_syndicated_exact_copy_is_one_evidence_and_funding_event(self):
        original = document('https://www.example.com/news/1001')
        original['source_kind'] = 'official'
        first = db.save_article(original)
        funding = {'track': 'startup', 'category': 'funding', 'entity_name': '甲科技',
                   'field': 'funding_event', 'value': {'round': None, 'amount_original': '近亿元', 'currency': None},
                   'quote': '甲科技完成近亿元融资。', 'paragraph_id': 'p2'}
        result = {'method': 'test-local', 'facts': [funding], 'companies': []}
        self.assertEqual(db.save_extraction(first, result), 1)
        syndicated = copy.deepcopy(original)
        syndicated['url'] = 'https://example.com/news/1001'
        second = db.save_article(syndicated)
        self.assertEqual(first['id'], second['id'])
        self.assertEqual(first['version'], second['version'])
        self.assertEqual(db.save_extraction(second, result), 0)
        self.assertEqual(db.one('SELECT count(*) AS n FROM articles WHERE duplicate_of IS NULL')['n'], 1)
        self.assertEqual(db.one('SELECT count(*) AS n FROM facts')['n'], 1)
        self.assertEqual(db.one('SELECT count(*) AS n FROM funding_events')['n'], 1)
        alias = db.one('SELECT * FROM article_aliases WHERE url=%s', (syndicated['url'],))
        self.assertEqual(alias['article_id'], first['id'])
        canonical = db.one('SELECT document FROM articles WHERE id=%s', (first['id'],))
        self.assertEqual(canonical['document']['url'], original['url'])
        self.assertEqual(db.one('SELECT count(*) AS n FROM article_versions')['n'], 1)

    def test_concurrent_syndicated_urls_resolve_to_one_article(self):
        def save_copy(index):
            row = document('https://publisher' + str(index) + '.example.com/news/1001')
            row['source_kind'] = 'official'
            return db.save_article(row)
        with ThreadPoolExecutor(max_workers=6) as pool:
            rows = list(pool.map(save_copy, range(12)))
        self.assertEqual(len({r['id'] for r in rows}), 1)
        self.assertEqual(db.one('SELECT count(*) AS n FROM articles WHERE duplicate_of IS NULL')['n'], 1)
        self.assertEqual(db.one('SELECT count(*) AS n FROM article_aliases')['n'], 11)

    def test_candidate_people_and_separate_track_views(self):
        article = db.save_article(document())
        team = {'track': 'startup', 'category': 'team', 'entity_name': '甲科技',
                'field': 'team_member', 'value': {'name': '张明', 'role': '创始人'},
                'quote': '创始人张明开发新型机器人。', 'paragraph_id': 'p3'}
        technology = {'track': 'industry', 'category': 'technology', 'entity_name': '机器人',
                      'field': 'technology', 'value': '开发新型机器人',
                      'quote': '创始人张明开发新型机器人。', 'paragraph_id': 'p3'}
        result = {'method': 'test-local', 'facts': [team, technology]}
        self.assertEqual(db.save_extraction(article, result), 2)
        person = db.one('SELECT * FROM people')
        self.assertEqual(person['name'], '张明')
        self.assertEqual(person['identity_status'], 'candidate')
        self.assertEqual(db.one('SELECT count(*) AS n FROM startup_facts')['n'], 1)
        self.assertEqual(db.one('SELECT count(*) AS n FROM industry_records')['n'], 1)
        self.assertEqual(db.save_extraction(article, result), 0)
        self.assertEqual(db.one('SELECT count(*) AS n FROM people')['n'], 1)

    def test_reextraction_deactivates_stale_facts_and_preserves_history(self):
        article = db.save_article(document())
        funding = {'track': 'startup', 'category': 'funding', 'entity_name': '甲科技',
                   'field': 'funding_event', 'value': {'round': None, 'amount_original': '近亿元', 'currency': None},
                   'quote': '甲科技完成近亿元融资。', 'paragraph_id': 'p2'}
        team = {'track': 'startup', 'category': 'team', 'entity_name': '甲科技',
                'field': 'team_member', 'value': {'name': '张明', 'role': '创始人'},
                'quote': '创始人张明开发新型机器人。', 'paragraph_id': 'p3'}
        initial = {'method': 'test-initial', 'facts': [funding, team]}
        updated = {'method': 'test-revised', 'facts': [team]}
        self.assertEqual(db.save_extraction(article, initial), 2)
        immutable_run = db.one('SELECT * FROM extraction_runs')
        self.assertEqual(db.save_extraction(article, updated), 0)
        self.assertEqual(db.one('SELECT count(*) AS n FROM facts')['n'], 2)
        self.assertEqual(db.one('SELECT count(*) AS n FROM facts WHERE active')['n'], 1)
        stale = db.one("SELECT * FROM facts WHERE field='funding_event'")
        self.assertFalse(stale['active'])
        self.assertEqual(stale['quote'], funding['quote'])
        self.assertEqual(db.one('SELECT count(*) AS n FROM extraction_runs')['n'], 2)
        preserved = db.one('SELECT result FROM extraction_runs WHERE id=%s', (immutable_run['id'],))
        self.assertEqual(preserved['result'], initial)
        # Returning an earlier candidate reactivates its original record, without duplication.
        self.assertEqual(db.save_extraction(article, {'method': 'test-restored', 'facts': [funding]}), 0)
        self.assertEqual(db.one('SELECT count(*) AS n FROM facts')['n'], 2)
        self.assertTrue(db.one('SELECT active FROM facts WHERE id=%s', (stale['id'],))['active'])
        self.assertEqual(db.one('SELECT count(*) AS n FROM facts WHERE active')['n'], 1)

    def test_schedule_is_persistent_and_safe_under_concurrency(self):
        source = registry.register({'name': '测试官网', 'kind': 'official', 'url': 'https://example.com/news', 'enabled': True, 'interval_minutes': 10})
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: worker.schedule(), range(4)))
        scheduled = db.rows('SELECT * FROM jobs WHERE source_id=%s', (source['id'],))
        self.assertEqual(len(scheduled), 1)
        self.assertEqual(scheduled[0]['kind'], 'discover')
        self.assertTrue(db.one('SELECT next_run_at>now() AS future FROM sources WHERE id=%s', (source['id'],))['future'])
        worker.schedule()
        self.assertEqual(db.one('SELECT count(*) AS n FROM jobs')['n'], 1)

    def test_api_blocks_cross_site_and_nonlocal_host(self):
        with patch.object(registry, 'import_original', return_value={'test': True}), TestClient(server.app) as client:
            self.assertEqual(client.get('/api/health').status_code, 200)
            self.assertEqual(client.get('/api/health', headers={'Host': 'attacker.example'}).status_code, 403)
            self.assertEqual(client.post('/api/search', json={'query': 'AI'}).status_code, 403)
            self.assertEqual(client.post('/api/search', headers={'Origin': 'https://attacker.example'}, json={'query': 'AI'}).status_code, 403)
            self.assertEqual(client.post('/api/search', headers={'Origin': 'http://127.0.0.1:18781'}, json={'query': 'AI'}).status_code, 403)
            response = client.post('/api/search', headers={'X-Local-Request': '1'}, json={'query': 'AI'})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['kind'], 'discover')

    def test_api_invalid_links_never_become_jobs(self):
        with patch.object(registry, 'import_original', return_value={}), TestClient(server.app) as client:
            response = client.post('/api/submit', headers={'X-Local-Request': '1'}, json={'urls': ['file:///private.txt', 'https://user:password@example.com/a'], 'source_kind': 'official'})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['queued'], 0)

    def test_ssrf_private_target_never_opens_http_client(self):
        with patch.object(acquisition.httpx, 'Client') as network:
            row = acquisition.acquire_url('http://127.0.0.1/private', source_kind='official')
        self.assertEqual(row['integrity_status'], 'PARSE_FAILED')
        self.assertFalse(row['analysis_allowed'])
        network.assert_not_called()

    def test_api_file_import_runs_through_durable_queue(self):
        with tempfile.TemporaryDirectory(prefix='wi-integration-') as folder:
            local_root = Path(folder)
            with patch.object(registry, 'import_original', return_value={}), patch.object(server, 'ROOT', local_root), patch.object(db, 'ROOT', local_root), patch.object(db, 'migrate'), TestClient(server.app) as client:
                response = client.post('/api/import', headers={'X-Local-Request': '1'}, files={'file': ('research.md', '# 产业研究\n\n市场需求持续增长。\n\n技术路线采用新架构。'.encode(), 'text/markdown')}, data={'url': 'https://example.com/research/2001', 'store_content': 'true'})
                self.assertEqual(response.status_code, 200)
                job_id = response.json()['id']
                persisted = db.one('SELECT * FROM jobs WHERE id=%s', (job_id,))
                self.assertEqual(persisted['status'], 'queued')
                self.assertTrue((local_root / 'uploads' / persisted['payload']['file']).exists())
                with patch('wi_extract.extract', return_value={'method': 'test-local', 'facts': [], 'companies': []}):
                    worker.run_job(worker.claim())
                completed = db.one('SELECT * FROM jobs WHERE id=%s', (job_id,))
                self.assertEqual(completed['status'], 'completed')
                article_response = client.get('/api/articles/' + completed['result']['article_id'])
                self.assertEqual(article_response.status_code, 200, article_response.text)
                article = article_response.json()
                self.assertTrue(article['analysis_allowed'])
                self.assertEqual(article['integrity_status'], 'FULL_VERIFIED')
                self.assertTrue(article['paragraphs'])


if __name__ == '__main__':
    runner = unittest.TextTestRunner(verbosity=2)
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PersistenceTests)
    result = runner.run(suite)
    report = {'schema': TEST_SCHEMA, 'tests': result.testsRun, 'success': result.wasSuccessful(),
              'failures': [{'test': str(case), 'traceback': trace} for case, trace in result.failures],
              'errors': [{'test': str(case), 'traceback': trace} for case, trace in result.errors],
              'production_data_modified': False}
    output = PROJECT / 'wechat-intelligence/acceptance/test-persistence.json'
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    sys.exit(not result.wasSuccessful())
