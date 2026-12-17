"""Regression boundaries discovered in real saved publisher responses."""
import json,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_acquisition as acquisition


def document(schema,body='<article><p>First summary.</p><p>Second summary.</p></article>'):
    return '<title>Research</title><h1>Research</h1><script type="application/ld+json">'+json.dumps(schema)+'</script>'+body


class PublisherDirectoryBoundaries(unittest.TestCase):
    def test_daily_latest_alias_remains_a_collection(self):
        schema={'@type':'CollectionPage','url':'https://publisher.example/daily/2026-11-02',
                'mainEntity':{'@type':'ItemList','itemListElement':[{'url':'https://publisher.example/story/1'},{'url':'https://publisher.example/story/2'}]}}
        row=acquisition.parse_document(document(schema),'https://publisher.example/daily','official')
        self.assertFalse(row['analysis_allowed']);self.assertFalse(row['integrity_checks']['not_directory_page'])

    def test_paginated_collection_uses_parent_canonical_without_becoming_fulltext(self):
        schema={'@graph':[{'@type':'WebPage','url':'https://publisher.example/perspectives/'},
                          {'@type':'CollectionPage','url':'https://publisher.example/perspectives/','mainEntity':{'@type':'ItemList'}}]}
        for url in ('https://publisher.example/perspectives/150/','https://publisher.example/perspectives/149/'):
            with self.subTest(url=url):self.assertFalse(acquisition.parse_document(document(schema),url,'official')['analysis_allowed'])

    def test_encoded_unicode_glossary_collection_matches_same_document(self):
        schema={'@graph':[{'@type':'CollectionPage','url':'https://publisher.example/glossary/夕小瑶科技说'}]}
        url='https://publisher.example/glossary/%E5%A4%95%E5%B0%8F%E7%91%B6%E7%A7%91%E6%8A%80%E8%AF%B4'
        row=acquisition.parse_document(document(schema),url,'official')
        self.assertFalse(row['analysis_allowed']);self.assertIn('CollectionPage',row['metadata']['current_page_schema_types'])

    def test_other_article_schema_does_not_cancel_directory_evidence(self):
        schema={'@graph':[{'@type':'CollectionPage','url':'https://publisher.example/perspectives/'},
                          {'@type':'NewsArticle','url':'https://publisher.example/stories/one'}]}
        row=acquisition.parse_document(document(schema),'https://publisher.example/perspectives/150/','official')
        self.assertFalse(row['analysis_allowed'])

    def test_same_url_newsarticle_can_disambiguate_unrelated_root_collection(self):
        url='https://publisher.example/story/one'
        schema={'@graph':[{'@type':'NewsArticle','url':url,'headline':'Research',
                          'isPartOf':{'@type':'CollectionPage','url':'https://publisher.example/category/ai/'}},
                         {'@type':'CollectionPage','url':'https://publisher.example/category/ai/'}]}
        row=acquisition.parse_document(document(schema),url,'public_republication')
        self.assertTrue(row['analysis_allowed']);self.assertTrue(row['integrity_checks']['not_directory_page'])

    def test_same_url_article_does_not_override_current_collection_node(self):
        url='https://publisher.example/explore'
        schema={'@graph':[{'@type':'NewsArticle','url':url},{'@type':'CollectionPage','url':url}]}
        self.assertFalse(acquisition.parse_document(document(schema),url,'official')['analysis_allowed'])

    def test_sinovation_body_and_unstructured_footer_choose_the_real_root(self):
        html='<title>Funding</title><h1>Funding</h1><div class="s-blog-body"><p>Funding announcement.</p><p>Investor details.</p></div><div class="s-blog-body">Share this story</div>'
        row=acquisition.parse_document(html,'https://www.sinovationventures.com/blog/funding','official')
        self.assertTrue(row['analysis_allowed']);self.assertEqual(len(row['paragraphs']),2)
        self.assertNotIn('Share this story',row['markdown'])

    def test_nested_publisher_roots_preserve_all_body_paragraphs(self):
        html='<h1>Funding</h1><div class="s-blog-body"><p>Introduction.</p><div class="s-blog-body"><p>Transaction details.</p><p>Investor statement.</p></div></div>'
        row=acquisition.parse_document(html,'https://www.sinovationventures.com/blog/funding','official')
        self.assertTrue(row['analysis_allowed']);self.assertEqual(len(row['paragraphs']),3)
        self.assertIn('Introduction.',row['markdown']);self.assertIn('Investor statement.',row['markdown'])

    def test_two_structured_sibling_roots_remain_ambiguous(self):
        html='<h1>Funding</h1><div class="s-blog-body"><p>Summary one.</p><p>More.</p></div><div class="s-blog-body"><p>Summary two.</p><p>More.</p></div>'
        row=acquisition.parse_document(html,'https://www.sinovationventures.com/blog/funding','official')
        self.assertFalse(row['analysis_allowed']);self.assertEqual(row['integrity_status'],'TITLE_ONLY')


if __name__=='__main__':unittest.main()
