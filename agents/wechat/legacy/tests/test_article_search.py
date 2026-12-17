"""Article-first regressions; synthetic rows only in isolated PostgreSQL."""
import json,sys,unittest,uuid,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_article_search as search

class SearchPureTests(unittest.TestCase):
    def test_date_window_has_23_natural_month_intersections(self):
        rows=list(search.month_windows('2025-01-01T00:00:00+08:00','2026-11-03T20:00:00+08:00'))
        self.assertEqual(len(rows),23)
        self.assertEqual(rows[-1][1].hour,20)

    def test_summary_and_unknown_date_not_body_or_query_date(self):
        row=search.normalize_result({'url':'https://mp.weixin.qq.com/s/ExamplePublicID','title':'Example','snippet':'Summary'})
        self.assertEqual(row['source_kind'],'wechat');self.assertIsNone(row['published_at'])
        self.assertNotIn('markdown',row)

    def test_external_article_is_not_assumed_wechat_original(self):
        row=search.normalize_result({'url':'https://news.example.test/2025/ai-funding','title':'AI融资','snippet':'Summary'})
        self.assertEqual(row['source_kind'],'public_republication')
        self.assertEqual(row['original_wechat_url'],'')

    def test_single_chinese_character_dictionary_not_relevant(self):
        rows=search.relevant_results('生数科技',[{'url':'https://dict.example.test/sheng','title':'生的意思','snippet':'生数科技'}])
        self.assertEqual(rows,[])
        self.assertEqual(search.relevant_results('生数科技',[{'url':'https://news.example.test/a','title':'生数科技融资','snippet':'公司消息'}])[0]['title'],'生数科技融资')

    def test_homepage_is_discovery_page_not_article(self):
        self.assertEqual(search.normalize_result({'url':'https://example.test/','title':'Example'})['record_type'],'DISCOVERY_PAGE')

    def test_pdf_document_and_unknown_product_slug_are_not_article_leads(self):
        self.assertEqual(search.normalize_result({'url':'https://disclosure.example.test/report.pdf'})['record_type'],'DOCUMENT_LINK')
        self.assertEqual(search.normalize_result({'url':'https://example.test/jnMetaCode'})['record_type'],'UNCLASSIFIED_PAGE')
        self.assertEqual(search.normalize_result({'url':'https://publisher.example.test/view/55089'})['record_type'],'ARTICLE_LEAD')

    def test_truncated_wechat_link_is_not_a_real_article_and_http_upgrades_tls(self):
        self.assertIsNone(search.normalize_result({'url':'http://mp.weixin.qq.com/s?','title':'not an article identifier'}))
        row=search.normalize_result({'url':'http://mp.weixin.qq.com/s?__biz=Example&mid=123&idx=1&sn=abc'})
        self.assertEqual(row['url'],'https://mp.weixin.qq.com/s?__biz=Example&idx=1&mid=123&sn=abc')
        self.assertIsNone(search.normalize_result({'url':'https://mp.weixin.qq.com/cgi-bin/readtemplate'}))
        self.assertIsNone(search.normalize_result({'url':'https://mp.weixin.qq.com/s/ExamplePublicID政策解读：https://example.test/article'}))
        self.assertIsNone(search.normalize_result({'url':'https://mp.weixin.qq.com/s/ExamplePublicID\\"'}))

class ArticleFirstPGTests(unittest.TestCase):
    def setUp(self):
        self.previous=db.SCHEMA;self.schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=self.schema;db.migrate()
    def tearDown(self):
        from psycopg import sql
        with db.connection() as conn:conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))
        db.SCHEMA=self.previous
    def test_unmapped_real_result_shape_persists_metadata_and_body_job_once(self):
        campaign=search.create_campaign('2025-01-01T00:00:00+08:00','2026-11-03T00:00:00+08:00')
        shard=search.ensure_shard(campaign['id'],'Synthetic AI','2025-01-01T00:00:00+08:00','2025-02-01T00:00:00+08:00',
            query='Synthetic AI funding January 2025',provider='web_tool_bridge')
        hit={'url':'https://news.example.test/news/story','title':'Synthetic AI funding','snippet':'search summary only'}
        proof={'actual_search':True,'method':'synthetic_isolated_test','tool_ref_id':'synthetic-test'}
        first=search.save_search_results(shard,[hit],provider='synthetic_test',proof=proof)
        second=search.save_search_results(shard,[hit],provider='synthetic_test',proof=proof)
        self.assertEqual(db.one('SELECT count(*) n FROM article_leads')['n'],1)
        self.assertEqual(db.one('SELECT count(*) n FROM articles')['n'],1)
        self.assertEqual(db.one('SELECT count(*) n FROM jobs')['n'],1)
        article=db.one('SELECT * FROM articles')
        self.assertEqual(article['integrity_status'],'TITLE_ONLY');self.assertFalse(article['analysis_allowed'])
        self.assertEqual(article['document']['paragraphs'],[])
        self.assertEqual(article['document']['summary'],'search summary only')
        self.assertEqual(db.one('SELECT attribution_status,account_id FROM article_leads'),{'attribution_status':'PENDING','account_id':None})
        self.assertEqual(first['body_jobs'],second['body_jobs'])
        self.assertFalse(first['directory_complete'])
        self.assertEqual(db.one('SELECT count(*) n FROM article_search_observations')['n'],2)

    def test_saved_tool_url_reparse_is_append_only_and_not_another_search(self):
        campaign=search.create_campaign('2025-01-01T00:00:00+08:00','2026-11-03T00:00:00+08:00')
        shard=search.ensure_shard(campaign['id'],'Synthetic account','2025-01-01T00:00:00+08:00','2025-02-01T00:00:00+08:00',query='Synthetic literal citation')
        url='https://mp.weixin.qq.com/s/SyntheticPublicID';malformed=url+'政策解读：https://example.test/'
        raw='Synthetic public citation: '+malformed
        proof={'method':'operator_web_tool','raw_tool_text':raw,'raw_tool_sha256':search.digest(raw),'searched_at':'2026-11-03T10:00:00Z'}
        oid=db.uid();lid=db.uid()
        db.one('''INSERT INTO article_search_observations(id,shard_id,query,provider,status,results,evidence_hash,proof)
            VALUES(%s,%s,%s,'web__run','SEARCHED_PARTIAL',%s,%s,%s) RETURNING id''',
            (oid,shard['id'],shard['query'],db.Jsonb([{'url':malformed}]),'prior-hash',db.Jsonb(proof)))
        db.one('''INSERT INTO article_leads(id,canonical_url,url,source_kind,first_observation_id,last_observation_id)
            VALUES(%s,%s,%s,'wechat',%s,%s) RETURNING id''',(lid,malformed,malformed,oid,oid))
        db.one('INSERT INTO article_lead_observations(lead_id,observation_id) VALUES(%s,%s) RETURNING lead_id',(lid,oid))
        db.one("UPDATE article_search_shards SET actual_search_count=1 WHERE id=%s RETURNING id",(shard['id'],))
        correction=[{'prior_lead_id':lid,'url':url}]
        result=search.reparse_tool_observation(oid,correction)
        self.assertEqual(result['saved_leads'],1)
        self.assertEqual(db.one('SELECT actual_search_count FROM article_search_shards WHERE id=%s',(shard['id'],))['actual_search_count'],1)
        self.assertEqual(db.one('SELECT url FROM article_leads WHERE id=%s',(lid,))['url'],malformed)
        observation=db.one('SELECT * FROM article_search_observations WHERE id=%s',(result['search_observation_id'],))
        self.assertTrue(observation['proof']['execution_reused']);self.assertFalse(observation['proof']['actual_search'])
        self.assertEqual(search.reparse_tool_observation(oid,correction)['already_reparsed'],True)

if __name__=='__main__':unittest.main()
