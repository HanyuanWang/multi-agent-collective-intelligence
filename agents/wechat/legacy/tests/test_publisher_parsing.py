"""Declared encodings and known live publisher structures; no network/DB."""
import json,sys,unittest,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_acquisition as acquisition


class PublisherParsingTests(unittest.TestCase):
    def test_declared_legacy_encoding_keeps_original_bytes_and_real_text(self):
        html='<meta http-equiv="Content-Type" content="text/html; charset=gb2312"><title>融资公告</title><article><p>睿首智能完成天使轮融资。</p><p>投资方为奇绩创坛。</p></article>'
        raw=html.encode('gb2312');digest=hashlib.sha256(raw).hexdigest()
        text,receipt=acquisition.decode_public_text(raw,'text/html')
        self.assertIn('奇绩创坛',text)
        self.assertEqual(receipt['charset_source'],'html_meta')
        self.assertEqual(receipt['declared_charset'],'gb2312')
        self.assertEqual(receipt['decoding_replacement_characters'],0)
        self.assertEqual(hashlib.sha256(raw).hexdigest(),digest)
        self.assertTrue(acquisition.parse_document(text,'https://stock.example/a','official')['analysis_allowed'])

    def test_explicit_http_header_has_priority_and_invalid_bytes_remain_incomplete(self):
        raw='<meta charset="gb2312"><title>真实公告</title><article><p>新融资公告。</p><p>投资机构。</p></article>'.encode('gb2312')
        text,receipt=acquisition.decode_public_text(raw,'text/html; charset=utf-8')
        self.assertEqual(receipt['charset_source'],'http_header')
        self.assertGreater(receipt['decoding_replacement_characters'],0)
        self.assertFalse(acquisition.parse_document(text,'https://publisher.example/a','official')['analysis_allowed'])

    def test_bom_and_unknown_charset_do_not_statistically_invent_decoding(self):
        text,receipt=acquisition.decode_public_text('<title>公告</title>'.encode('utf-16'),'text/html')
        self.assertIn('公告',text);self.assertEqual(receipt['charset_source'],'bom')
        text,receipt=acquisition.decode_public_text(b'<meta charset="not-real-encoding">\xff','text/html')
        self.assertIn('unsupported_declaration',receipt['charset_source'])
        self.assertGreater(receipt['decoding_replacement_characters'],0)

    def test_known_story_containers_recover_without_promoting_generic_main(self):
        samples=(
            ('https://www.generalcatalyst.com/stories/quantum-news','<div class="c-story-content"><div class="text-rich-text in-blog"><p>Funding announcement.</p><p>The team explains its product.</p></div></div>','generalcatalyst_story'),
            ('https://www.sinovationventures.com/blog/funding','<div class="s-blog-body"><p>Funding announcement.</p><p>The investor explains its role.</p></div>','sinovation_blog'),
            ('https://sequoiacap.com/article/interview','<section data-framer-name="Content"><p>The founder explains the company.</p><p>More interview content.</p></section>','sequoia_story'),
        )
        for url,body,profile in samples:
            with self.subTest(profile=profile):
                html='<title>Interview</title><h1>Interview</h1><main>'+body+'</main>'
                row=acquisition.parse_document(html,url,'official')
                self.assertTrue(row['analysis_allowed']);self.assertEqual(row['metadata']['publisher_layout'],profile)
                self.assertEqual(row['integrity_checks']['body_locator'],'publisher_article_layout')
                unrelated=acquisition.parse_document(html,url.replace(url.split('/')[2],'unrelated.example'),'official')
                self.assertFalse(unrelated['analysis_allowed'])

    def test_known_layout_does_not_promote_directory_teasers_or_paywall(self):
        body='<section data-framer-name="Content"><p>One teaser.</p><p>Another teaser.</p></section>'
        html='<title>Stories</title><h1>Stories</h1><main>'+body+'</main>'
        for url in ('https://sequoiacap.com/','https://sequoiacap.com/article/','https://sequoiacap.com/blog/','https://sequoiacap.com/category/ai/'):
            with self.subTest(url=url):self.assertFalse(acquisition.parse_document(html,url,'official')['analysis_allowed'])
        cards='<div data-framer-name="Article"><p>Summary one.</p></div><div data-framer-name="Article"><p>Summary two.</p></div>'
        self.assertFalse(acquisition.parse_document(html.replace(body,'<section data-framer-name="Content">'+cards+'</section>'),'https://sequoiacap.com/article/roundup','official')['analysis_allowed'])
        paywall=html.replace('Another teaser.','登录后阅读全文')
        self.assertFalse(acquisition.parse_document(paywall,'https://sequoiacap.com/article/premium','official')['analysis_allowed'])

    def test_known_story_date_comes_from_actual_visible_timestamp_only(self):
        html='<h1>Quantum company</h1><div class="news_hero-content"><div class="news_content-last">October 8, 2026</div><div class="news_author-name">Alexa Liautaud</div></div><div class="c-story-content"><div class="text-rich-text in-blog"><p>Company news.</p><p>Investor commentary.</p></div></div>'
        row=acquisition.parse_document(html,'https://www.generalcatalyst.com/stories/quantum-company','official')
        self.assertEqual(row['published_at'],'2026-10-08');self.assertEqual(row['author'],'Alexa Liautaud')
        self.assertEqual(row['metadata']['published_at_evidence']['value'],'October 8, 2026')
        missing=acquisition.parse_document(html.replace('October 8, 2026','Latest news'),'https://www.generalcatalyst.com/stories/quantum-company','official')
        self.assertIsNone(missing['published_at']);self.assertNotIn('published_at_evidence',missing['metadata'])

    def test_current_newsarticle_nested_category_is_not_the_current_page(self):
        url='https://tech.ifeng.com/c/real'
        schema={'@context':'https://schema.org','@graph':[{'@type':'NewsArticle','url':url,'headline':'AI funding',
                'isPartOf':{'@type':'CollectionPage','url':'https://tech.ifeng.com/digi/'}}]}
        html='<script type="application/ld+json">'+json.dumps(schema)+'</script><h1>AI funding</h1><article><p>Funding news.</p><p>Investor evidence.</p></article>'
        row=acquisition.parse_document(html,url,'public_republication')
        self.assertTrue(row['analysis_allowed']);self.assertTrue(row['integrity_checks']['not_directory_page'])
        self.assertEqual(row['metadata']['current_page_schema_types'],['NewsArticle'])
        schema['@graph'].append({'@type':'CollectionPage','url':url})
        collection=html.replace(json.dumps({'@context':'https://schema.org','@graph':[schema['@graph'][0]]}),json.dumps(schema))
        self.assertFalse(acquisition.parse_document(collection,url,'public_republication')['analysis_allowed'])

    def test_graph_collection_unknown_route_and_multiple_article_cards_stay_partial(self):
        url='https://publisher.example/explore'
        schema={'@graph':[{'@type':'CollectionPage','@id':url}]}
        html='<script type="application/ld+json">'+json.dumps(schema)+'</script><title>Explore</title><article><p>Card one.</p><p>Card two.</p></article>'
        self.assertFalse(acquisition.parse_document(html,url,'official')['analysis_allowed'])
        multiple='<title>Collection</title><div><article><p>First.</p><p>Summary.</p></article><article><p>Second.</p><p>Summary.</p></article></div>'
        self.assertFalse(acquisition.parse_document(multiple,url,'official')['analysis_allowed'])

    def test_local_html_import_without_url_remains_supported(self):
        html='<title>Authorized archive</title><article><p>First paragraph.</p><p>Second paragraph.</p></article>'
        self.assertTrue(acquisition.import_file('archive.html',html.encode())['analysis_allowed'])


if __name__=='__main__':unittest.main()
