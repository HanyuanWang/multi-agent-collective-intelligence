"""NUL regression coverage; PostgreSQL writes only an isolated test schema."""
import sys,json,re,uuid,hashlib,os,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_article_search as search

class SearchNulPureTests(unittest.TestCase):
    def test_nested_projection_is_visible_and_does_not_mutate_evidence(self):
        original={'title':'A\x00B','nested':[{'snippet':'C\x00D'}]}
        projected=search._db_projection(original)
        self.assertEqual(projected,{'title':'A\ufffdB','nested':[{'snippet':'C\ufffdD'}]})
        self.assertEqual(original['title'],'A\x00B')
        self.assertEqual(search._nul_count(projected),0)

    def test_primary_url_nul_is_rejected_and_text_is_not_fabricated(self):
        for url in ('https://example.test/news/a\x00b','https://example.test/news/a%00b'):
            self.assertIsNone(search.normalize_result({'url':url,'title':'Synthetic invalid URL'}))
        item={'url':'https://example.test/news/story','title':'A\x00B','snippet':'C\x00D',
              'publisher':'P\x00Q','account_name_hint':'X\x00Y','attribution_statement':'F\x00G',
              'original_wechat_url':'https://mp.weixin.qq.com/s/Public%00ID'}
        result=search.normalize_result(item)
        self.assertEqual(result['title'],'A\ufffdB')
        self.assertEqual(result['snippet'],'C\ufffdD')
        self.assertEqual(result['original_wechat_url'],'')
        self.assertEqual(search._nul_count(result),0)
        self.assertIsNone(result['published_at'])

    def test_key_collision_does_not_silently_drop_source_values(self):
        with self.assertRaisesRegex(ValueError,'ambiguous JSON keys'):
            search._db_projection({'K\x00':'one','K\ufffd':'two'})

class SearchNulIsolatedPGTests(unittest.TestCase):
    def setUp(self):
        base=Path(os.getenv('WI_TEST_EVIDENCE_ROOT',str(ROOT/'.test-tmp'/'search-control')))
        self.folder=base/uuid.uuid4().hex;self.folder.mkdir(parents=True)
        self.previous=db.SCHEMA
        self.schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=self.schema;db.migrate()
        self.root_patch=patch.object(db,'ROOT',self.folder);self.root_patch.start()

    def tearDown(self):
        from psycopg import sql
        try:
            self.assertRegex(self.schema,r'^wi_test_[a-f0-9]{32}$')
            with db.connection() as conn:
                conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))
        finally:
            self.root_patch.stop();db.SCHEMA=self.previous

    def test_actual_import_projection_raw_proof_idempotence_and_unsafe_url(self):
        campaign=search.create_campaign('2025-01-01T00:00:00+08:00','2025-02-01T00:00:00+08:00')
        url='https://news.example.test/news/synthetic-nul'
        bad='https://news.example.test/news/bad\x00url'
        encoded='https://news.example.test/news/bad%00url'
        raw='Synthetic isolated test citation '+url+'\nTitle A\x00B\n'+bad+'\n'+encoded
        record={'subject':'Synthetic NUL import','window_start':'2025-01-01T00:00:00+08:00',
                'window_end':'2025-02-01T00:00:00+08:00','query':'Synthetic NUL import January 2025',
                'provider':'web__run','tool_ref_id':'synthetic-isolated-test-nul','searched_at':'2026-11-04T00:00:00Z',
                'raw_tool_text':raw,'raw_tool_sha256':search.digest(raw),
                'results':[{'url':url,'title':'A\x00B','snippet':'C\x00D','publisher':'P\x00Q','account_name_hint':'X\x00Y'},
                           {'url':bad,'title':'Invalid literal URL'},{'url':encoded,'title':'Invalid encoded URL'}]}
        folder=self.folder/'acceptance';folder.mkdir()
        manifest=folder/'synthetic.json';manifest.write_text(json.dumps({'searches':[record]},ensure_ascii=False),encoding='utf-8')
        first=search.import_tool_searches(campaign['id'],manifest)
        second=search.import_tool_searches(campaign['id'],manifest)
        self.assertTrue(second['outcomes'][0]['already_imported'])
        self.assertEqual(db.one('SELECT count(*) n FROM article_search_observations')['n'],1)
        self.assertEqual(db.one('SELECT count(*) n FROM article_leads')['n'],1)
        self.assertEqual(db.one('SELECT count(*) n FROM jobs')['n'],1)
        observation=db.one('SELECT * FROM article_search_observations')
        lead=db.one('SELECT * FROM article_leads')
        self.assertEqual(lead['title'],'A\ufffdB');self.assertEqual(lead['snippet'],'C\ufffdD')
        self.assertEqual(observation['proof']['raw_tool_sha256'],record['raw_tool_sha256'])
        self.assertNotEqual(search.digest(observation['proof']['raw_tool_text']),record['raw_tool_sha256'])
        projection=observation['proof']['database_projection']
        self.assertEqual(projection['raw_tool_text_database_sha256'],search.digest(observation['proof']['raw_tool_text']))
        self.assertEqual(projection['rejected_url_result_indexes'],[1,2])
        self.assertEqual([r['url'] for r in observation['results'][1:]],['',''])
        self.assertTrue(all(r['fetch_allowed'] is False for r in observation['results'][1:]))
        self.assertEqual(search._nul_count(observation['proof']),0)
        self.assertEqual(search._nul_count(observation['results']),0)
        path=Path(observation['raw_evidence_path']);saved=json.loads(path.read_text('utf-8'))
        self.assertEqual(saved['proof']['raw_tool_text'],raw)
        self.assertEqual(saved['results'][0]['title'],'A\x00B')
        self.assertEqual(projection['original_evidence_sha256'],hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(search._original_tool_text(observation),raw)
        job=db.one('SELECT * FROM jobs');self.assertEqual(search._nul_count(job['payload']),0)
        article=db.one('SELECT * FROM articles')
        self.assertEqual(article['integrity_status'],'TITLE_ONLY');self.assertFalse(article['analysis_allowed'])
        before_bytes=path.read_bytes();path.write_text('synthetic tampered test only',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'哈希不符'):search._original_tool_text(observation)
        path.write_bytes(before_bytes)
        self.assertEqual(search._original_tool_text(observation),raw)

if __name__=='__main__':unittest.main()

