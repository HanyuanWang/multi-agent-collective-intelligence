"""Production query strategy and URL-grounded research resource safeguards."""
import sys,unittest,tempfile
from pathlib import Path
from datetime import datetime,timezone
from unittest.mock import patch
APP=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(APP.parent/'.local-deps'),str(APP)]
import wi_article_search as search
from wi_research_search import (STARTUP_TOPICS,INDUSTRY_TOPICS,RESEARCH_DIMENSIONS,
    balanced_topic_specs,build_query,build_balanced_queries,related_topics,classify_research_material)

START='2025-01-01T00:00:00+08:00'
END='2025-02-01T00:00:00+08:00'

class ResearchSearchTests(unittest.TestCase):
    def test_equal_tracks_keep_all_legacy_topics_and_eight_domains(self):
        specs=balanced_topic_specs(search.TOPICS)
        self.assertEqual(search.TOPICS,STARTUP_TOPICS)
        a=[v for v in specs if v['track']=='startup'];b=[v for v in specs if v['track']=='industry']
        self.assertEqual(len(a),len(b))
        self.assertEqual([x['topic'] for x in a],list(STARTUP_TOPICS))
        self.assertEqual({x['domain'] for x in b},set(INDUSTRY_TOPICS))
        self.assertEqual({x['dimension'] for x in b},set(RESEARCH_DIMENSIONS))
        self.assertTrue(all(not x['actual_search_executed'] for x in specs))

    def test_industry_does_not_require_company_or_funding(self):
        q=build_query(topic='AI Agent',track='industry',dimension='technology_comparison',start=START,end=END)
        self.assertIn('技术路线 技术比较',q)
        self.assertNotIn('融资',q);self.assertNotIn('创业',q)
        self.assertIn('after:2025-01-01 before:2025-02-01',q)
        self.assertNotIn('site:',q)

    def test_startup_query_keeps_original_strategy(self):
        q=build_query(topic='AI Agent',track='startup',start=START,end=END)
        self.assertEqual(q,'"AI Agent" 融资 创业 人工智能 after:2025-01-01 before:2025-02-01')

    def test_config_rotation_is_deterministic_and_changes_research_pairs(self):
        a=balanced_topic_specs(config={'rotation':2})
        self.assertEqual(a,balanced_topic_specs(config={'rotation':2}))
        self.assertNotEqual(a,balanced_topic_specs(config={'rotation':1}))
        self.assertEqual(len({(x['topic'],x['dimension']) for x in a if x['track']=='industry'}),len(STARTUP_TOPICS))

    def test_underspecified_config_fails_instead_of_duplicate_padding(self):
        with self.assertRaises(ValueError):
            balanced_topic_specs(config={'industry_topics':{'foundation_models':['大语言模型']},'research_dimensions':['technology_comparison']})

    def test_invalid_window_and_track_are_rejected(self):
        with self.assertRaises(ValueError):build_query(topic='AI',track='industry',dimension='competition',start=END,end=START)
        with self.assertRaises(ValueError):build_query(topic='AI',track='invalid',start=START,end=END)
        with self.assertRaises(ValueError):build_query(topic='AI',track='startup',start='2025-01-01',end=END)

    def test_half_day_end_ceil_is_only_query_hint(self):
        qs=build_balanced_queries(START,'2025-01-20T12:00:00+08:00')
        self.assertTrue(all('before:2025-01-21' in x['query'] for x in qs))
        self.assertTrue(all(not x['publication_date_from_query'] for x in qs))

    def test_topic_families_are_search_associations(self):
        self.assertIn('验证器与奖励模型',related_topics('RSI'))
        self.assertIn('Harness自改进',related_topics('模型自进化'))
        self.assertIn('AI电源与数据中心',related_topics('GPU'))
        self.assertIn('推理优化',related_topics('AI算力'))

    def test_seed_persists_track_context_without_network_and_does_not_claim_search(self):
        campaign={'id':'synthetic','window_start':START,'window_end':END,'parameters':{}}
        calls=[]
        def shard(*args,**kwargs):
            calls.append(kwargs);return {'id':'s'+str(len(calls))}
        with patch.object(search.db,'one',return_value=campaign),patch.object(search.db,'rows',side_effect=AssertionError('No member/company lookup requested')),patch.object(search,'ensure_shard',side_effect=shard),patch.object(search.db,'enqueue',side_effect=AssertionError('Tool bridge must not enqueue autonomous search')):
            result=search.seed_campaign('synthetic',provider='web_tool_bridge',include_members=False,include_companies=False)
        self.assertEqual(result['actual_searches_executed'],0)
        self.assertEqual(result['network_requests'],0)
        self.assertEqual(result['planned_track_counts'],{'startup':19,'industry':19})
        self.assertEqual(len(calls),38)
        self.assertEqual({x['cursor']['research_strategy']['track'] for x in calls},{'startup','industry'})

    def test_paper_html_and_reports_are_resources_not_media_articles(self):
        for url,kind in [
            ('https://arxiv.org/html/2601.12345v2','RESEARCH_PAPER'),
            ('https://arxiv.org/abs/2601.12345','RESEARCH_PAPER'),
            ('https://www.nature.com/articles/s41586-025-12345-6','RESEARCH_PAPER'),
            ('https://openreview.net/forum?id=Abc123','RESEARCH_PAPER'),
            ('https://hai.stanford.edu/ai-index/2025-ai-index-report','REPORT'),
            ('https://institution.example/reports/ai-2025.pdf','REPORT'),
            ('https://swebench.com/','BENCHMARK'),
        ]:
            with self.subTest(url=url):
                row=search.normalize_result({'url':url,'title':'AI技术研究'})
                self.assertEqual(row['record_type'],'DOCUMENT_LINK')
                self.assertEqual(row['research_material_type'],kind)
                self.assertEqual(row['original_source_url'],url)
                self.assertTrue(row['research_body_candidate'])
                self.assertFalse(row['research_material_evidence']['independent_content_verification'])

    def test_journal_downloads_and_paper_readers_do_not_count_as_news(self):
        for url in ('https://www.ijcesen.com/index.php/ijcesen/article/download/5000/1894/11823',
                    'https://jcst.ict.ac.cn/cn/article/id/1738',
                    'https://academ.us/article/2607.08028/',
                    'https://aipaper.jasonlin.tech/p/jietang-2508.06471/',
                    'https://www.canyam.com/en/article/paper-abstract/4760023'):
            with self.subTest(url=url):
                row=search.normalize_result({'url':url,'title':'AI研究论文'})
                self.assertEqual(row['record_type'],'DOCUMENT_LINK')
                self.assertFalse(row['research_material_evidence']['original_publication_identity_verified'])

    def test_declared_flag_cannot_hide_real_media_article_or_fake_host(self):
        for url in ('https://www.36kr.com/p/123456789','https://publisher.example/articles/ai-industry-analysis',
                    'https://www.nature.com/articles/d41586-025-12345-6',
                    'https://arxiv.org.attacker.example/articles/AI'):
            with self.subTest(url=url):
                row=search.normalize_result({'url':url,'title':'AI行业深度研究','research_material_type':'RESEARCH_PAPER'})
                self.assertEqual(row['record_type'],'ARTICLE_LEAD')
                self.assertNotIn('research_material_type',row)

    def test_generic_pdf_is_document_not_verified_paper_from_flag(self):
        row=search.normalize_result({'url':'https://example.org/files/unknown.pdf','title':'AI技术资料','research_material_type':'RESEARCH_PAPER'})
        self.assertEqual(row['record_type'],'DOCUMENT_LINK')
        self.assertEqual(row['research_material_type'],'GENERIC_DOCUMENT')
        self.assertTrue(row['research_body_candidate'])
        self.assertFalse(row['research_material_evidence']['declared_type_accepted_as_proof'])

    def test_saved_material_preserves_metadata_and_same_body_quota_job(self):
        shard={'id':'synthetic-shard','campaign_id':'synthetic-campaign','query':'AI Agent 技术路线','source_subject':'AI Agent','account_id':None}
        captured=[]
        def fake_one(sql,args=()):
            captured.append((sql,args))
            if 'INSERT INTO article_search_observations' in sql:return {'id':'synthetic-observation'}
            if 'INSERT INTO article_leads' in sql:return {'id':'synthetic-lead'}
            return {'id':'other'}
        with tempfile.TemporaryDirectory(prefix='research-search-test-',dir=APP/'tests'/'fixtures') as tmp:
            self.assertTrue(Path(tmp).resolve().is_relative_to(APP.resolve()))
            with patch.object(search.db,'ROOT',Path(tmp)),patch.object(search.db,'one',side_effect=fake_one),patch.object(search.db,'enqueue',return_value={'id':'synthetic-job'}) as enq,patch.object(search.db,'save_article',side_effect=AssertionError('Research resource must not create a media article')):
                result=search.save_search_results(shard,[{'url':'https://arxiv.org/html/2601.12345','title':'AI Agent研究'}],provider='synthetic_test',proof={'actual_search':True,'scope':'isolated mock test, no real search'})
        self.assertEqual(len(result['body_jobs']),1)
        payload=enq.call_args.args[1]
        self.assertEqual(payload['record_type'],'DOCUMENT_LINK')
        self.assertEqual(payload['research_material_type'],'RESEARCH_PAPER')
        self.assertEqual(payload['channel_id'],'article_body')
        self.assertFalse(payload['allow_model'])
        meta=next(args[-1].obj for sql,args in captured if 'INSERT INTO article_leads' in sql)
        self.assertEqual(meta['research_material_type'],'RESEARCH_PAPER')
        self.assertEqual(meta['original_source_url'],'https://arxiv.org/html/2601.12345')

if __name__=='__main__':unittest.main()
