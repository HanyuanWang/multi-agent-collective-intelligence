"""Actual saved navigation fragments plus semantic body-boundary regressions.

All inputs are local. The saved fixture is never inserted into the product DB.
"""
import hashlib,json,sys,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_acquisition as acq


class NavigationBodySelectionTests(unittest.TestCase):
    def test_twelve_real_saved_navigation_cards_are_not_article_bodies(self):
        data=json.loads((Path(__file__).parent/'fixtures/ms-navigation-records.saved.json').read_text('utf-8'))
        self.assertEqual(len(data['records']),12)
        with patch.object(acq,'fetch_public',side_effect=AssertionError('offline only')):
            for saved in data['records']:
                with self.subTest(article_id=saved['article_id']):
                    self.assertEqual(hashlib.sha256(saved['html'].encode()).hexdigest(),saved['html_sha256'])
                    row=acq.parse_document(saved['html'],saved['url'],saved['source_kind'],title=saved['title'])
                    self.assertFalse(row['analysis_allowed'])
                    self.assertNotIn(row['integrity_status'],{'FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL'})
                    self.assertFalse(row['integrity_checks']['article_body_found'])
                    self.assertGreater(row['metadata']['navigation_body_candidates_rejected'],0)
                    self.assertEqual(row['markdown'],'')

    def test_actual_saved_article_roots_remain_readable(self):
        data=json.loads((Path(__file__).parent/'fixtures/ms-navigation-body-positives.saved.json').read_text('utf-8'))
        self.assertTrue(data['records'])
        with patch.object(acq,'fetch_public',side_effect=AssertionError('offline only')):
            for saved in data['records']:
                with self.subTest(article_id=saved['article_id']):
                    self.assertEqual(hashlib.sha256(saved['html'].encode()).hexdigest(),saved['html_sha256'])
                    row=acq.parse_document(saved['html'],saved['url'],saved['source_kind'],title=saved['title'])
                    self.assertTrue(row['analysis_allowed'])
                    self.assertTrue(row['integrity_checks']['article_body_found'])

    def test_navigation_ancestors_are_rejected_and_later_main_article_is_selected(self):
        wrappers=[('<nav>','</nav>'),('<div role="navigation">','</div>'),
                  ('<div id="globalNav">','</div>'),('<section class="brand-nav-submenu">','</section>')]
        for opening,closing in wrappers:
            with self.subTest(wrapper=opening):
                html=opening+'<article><h1>Navigation promotion</h1><p>Other story summary.</p><p>More navigation copy.</p></article>'+closing
                html+='<main><article><h1>融资公告</h1><p>甲公司完成种子轮融资。</p><p>资金用于研发。</p></article></main>'
                row=acq.parse_document(html,'https://publisher.example/news/funding','official')
                self.assertTrue(row['analysis_allowed'])
                self.assertEqual(row['title'],'融资公告')
                self.assertIn('甲公司完成种子轮融资',row['markdown'])
                self.assertNotIn('navigation copy',row['markdown'])

    def test_main_used_as_navigation_does_not_become_a_body_fallback(self):
        html='<title>Story</title><meta property="og:type" content="article"><main role="navigation"><article><p>'+('Navigation teaser. '*100)+'</p><p>Another teaser.</p></article></main>'
        row=acq.parse_document(html,'https://publisher.example/story/1','official')
        self.assertFalse(row['analysis_allowed'])
        self.assertFalse(row['integrity_checks']['article_body_found'])

    def test_short_real_article_and_navigation_research_topic_are_preserved(self):
        html='<main><article class="navigation-research"><h1>导航技术融资</h1><p>甲公司完成融资。</p><p>研发机器人导航。</p></article></main>'
        row=acq.parse_document(html,'https://publisher.example/story/short','official')
        self.assertTrue(row['analysis_allowed'])
        self.assertIn('研发机器人导航',row['markdown'])
        self.assertLess(len(row['markdown']),100)

    def test_navigation_inside_real_body_is_removed_without_losing_body(self):
        html='<title>真实融资</title><article><div role="navigation"><article><p>Unrelated teaser.</p><p>Read more.</p></article></div><p>公司完成A轮融资。</p><p>投资款用于芯片研发。</p></article>'
        row=acq.parse_document(html,'https://publisher.example/news/2','official')
        self.assertTrue(row['analysis_allowed'])
        self.assertNotIn('Unrelated teaser',row['markdown'])
        self.assertIn('投资款用于芯片研发',row['markdown'])
        self.assertEqual(row['metadata']['navigation_regions_removed_from_body'],1)

    def test_legitimate_main_fallback_after_navigation_still_works(self):
        html='<title>真实公告</title><meta property="og:type" content="article"><div id="globalNav"><article><p>Promo one.</p><p>Promo two.</p></article></div><main><p>公司发布AI产品。</p><p>客户开始试用。</p></main>'
        row=acq.parse_document(html,'https://publisher.example/news/3','official')
        self.assertTrue(row['analysis_allowed'])
        self.assertEqual(row['integrity_checks']['body_locator'],'main_container')
        self.assertNotIn('Promo',row['markdown'])


if __name__=='__main__':unittest.main()
