import io
import socket
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / '.local-deps'), str(ROOT / 'wechat-intelligence')]
import wi_acquisition as acq


class AcquisitionTests(unittest.TestCase):
    def test_final_redirect_destination_collection_is_not_fulltext(self):
        html='<title>Research and perspectives</title><article><p>Article one summary.</p><p>Article two summary.</p></article>'
        for path in ('/research/','/blog/','/stories/','/news/','/blog/page2/','/blog/subscribe/'):
            with self.subTest(path=path):
                raw={'text':html,'url':'https://example.com'+path,'status_code':200,
                     'content_type':'text/html','body':html.encode()}
                with patch.object(acq,'fetch_public',return_value=raw):
                    row=acq.acquire_url('https://example.com/stories/old-article/','official')
                self.assertEqual(row['url'],raw['url'])
                self.assertFalse(row['analysis_allowed'])
                self.assertEqual(row['integrity_status'],'PARTIAL_CONTENT')

    def test_category_page_and_article_cards_cannot_be_fulltext(self):
        html='<title>研究目录</title><article><p>标题和摘要。</p><p>更多文章。</p></article>'
        row=acq.parse_document(html,'https://example.com/category/research/','official')
        self.assertFalse(row['analysis_allowed'])
        self.assertFalse(row['integrity_checks']['not_directory_page'])
        self.assertNotEqual(row['integrity_status'],'FULL_VERIFIED')

    def test_related_sidebar_does_not_turn_an_actual_article_into_a_catalog(self):
        html='<title>产业访谈</title><main><article><p>访谈正文第一段。</p><p>访谈正文第二段。</p></article><aside><article>相关文章卡片</article></aside></main>'
        row=acq.parse_document(html,'https://example.com/article/interview/','official')
        self.assertTrue(row['analysis_allowed'])
        self.assertTrue(row['integrity_checks']['not_directory_page'])

    def test_wechat_real_body_and_evidence(self):
        row = acq.parse_document('<h1 id="activity-name">新融资</h1><div id="js_name">投资机构</div><div id="js_content"><h2>团队</h2><p>公司近日完成近亿元融资。</p><p>创始人张明曾任研发总监。</p></div>', 'https://mp.weixin.qq.com/s/abc')
        self.assertEqual(row['integrity_status'], 'FULL_VERIFIED')
        self.assertTrue(row['analysis_allowed'])
        self.assertEqual(row['paragraphs'][1]['id'], 'p2')
        self.assertIn('近亿元', row['paragraphs'][1]['text'])

    def test_long_access_restriction_is_not_complete(self):
        row = acq.parse_document('<title>请验证</title><main>' + '导航推荐' * 1000 + '环境异常，请完成验证' + '</main>', 'https://mp.weixin.qq.com/s/abc')
        self.assertEqual(row['integrity_status'], 'ACCESS_RESTRICTED')
        self.assertFalse(row['analysis_allowed'])

    def test_partial_assets_preserves_tables_links(self):
        row = acq.parse_document('<title>产业研究</title><article><p>市场增长率为百分之十。</p><p>技术路线如下。</p><img data-src="/chart.png" alt="市场图"><table><tr><th>年份</th><th>规模</th></tr><tr><td>2025</td><td>10亿元</td></tr></table><a href="/report.pdf">原始附件</a></article>', 'https://example.com/news/1', 'official')
        self.assertEqual(row['integrity_status'], 'TEXT_COMPLETE_ASSETS_PARTIAL')
        self.assertEqual(row['assets'][0]['url'], 'https://example.com/chart.png')
        self.assertEqual(row['tables'][0]['rows'][1], ['2025', '10亿元'])
        self.assertTrue(row['links'][0]['attachment'])

    def test_structural_not_length_only(self):
        row = acq.parse_document('<title>文章</title><div>' + '很长的导航' * 3000 + '</div>', 'https://example.com', 'official')
        self.assertEqual(row['integrity_status'], 'TITLE_ONLY')
        row = acq.parse_document('<title>短公告</title><article><p>甲公司成立。</p><p>开发新型芯片。</p></article>', 'https://example.com', 'official')
        self.assertTrue(row['analysis_allowed'])

    def test_truncated_article_cannot_analyze(self):
        row = acq.parse_document('<title>研究</title><article><p>市场研究。</p><p>登录后阅读全文</p></article>', 'https://example.com', 'official')
        self.assertEqual(row['integrity_status'], 'PARTIAL_CONTENT')
        self.assertFalse(row['analysis_allowed'])

    def test_sanitizes_active_html(self):
        row = acq.parse_document('<title>研究</title><article><script>alert(1)</script><p onclick="alert(1)">技术路线。</p><p>市场数据。<a href="javascript:alert(1)">说明</a></p></article>', 'https://example.com', 'official')
        self.assertNotIn('<script', row['html'])
        self.assertNotIn('onclick', row['html'])
        self.assertNotIn('javascript:', row['html'])

    def test_import_metadata_only_never_retains_body(self):
        row = acq.import_file('合法导出.md', '# 研究\n\n融资近亿元。\n\n公司开发机器人。'.encode(), store_content=False)
        self.assertEqual(row['integrity_status'], 'TITLE_ONLY')
        self.assertEqual(row['paragraphs'], [])
        self.assertFalse(row['analysis_allowed'])

    def test_private_and_mixed_dns_rejected(self):
        public = (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443))
        private = (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', 443))
        with patch.object(acq.socket, 'getaddrinfo', return_value=[public, private]):
            with self.assertRaises(acq.AcquisitionError):
                acq.safe_url('https://example.com')
        for url in ['file:///etc/passwd', 'https://user:secret@example.com', 'https://localhost', 'https://example.com:8080']:
            with self.assertRaises(acq.AcquisitionError):
                acq.safe_url(url)

    def test_dns_rebinding_target_validated(self):
        public = (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443))
        private = (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('10.0.0.1', 443))
        with patch.object(acq.socket, 'getaddrinfo', side_effect=[[public], [private]]):
            with self.assertRaises(acq.AcquisitionError):
                acq._pinned_target('https://example.com')

    def test_empty_search_does_not_claim_no_articles(self):
        with patch.object(acq, 'fetch_public', return_value={'body': b'<rss><channel/></rss>'}):
            with self.assertRaisesRegex(acq.DiscoveryUnavailable, '不代表'):
                acq.discover('芯片', '测试账号')

    def test_whole_pdf_pages_are_required(self):
        from pypdf import PdfWriter
        writer = PdfWriter()
        writer.add_blank_page(width=300, height=300)
        stream = io.BytesIO()
        writer.write(stream)
        row = acq.import_file('scanned.pdf', stream.getvalue())
        self.assertFalse(row['analysis_allowed'])
        self.assertEqual(row['integrity_status'], 'PARTIAL_CONTENT')


if __name__ == '__main__':
    unittest.main()
