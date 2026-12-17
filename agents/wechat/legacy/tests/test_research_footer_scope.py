import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import wi_industry_research as research
from wi_industry_research import analyze_research, _paragraphs, _sha


class ResearchFooterScopeTests(unittest.TestCase):
    def document(self, url, marker):
        return {'title': 'AI 推理成本研究', 'url': url, 'analysis_allowed': True,
            'integrity_status': 'TEXT_COMPLETE_ASSETS_PARTIAL',
            'paragraphs': [{'id':'p3','text':'AI 推理模型的成本下降 20%。'},
                {'id':'p9','text':marker},
                {'id':'p12','text':'推荐企业融资 200 亿元，ARR 达 80 亿元。'}]}

    def test_exact_host_footer_excludes_quantities_without_mutating_anchor(self):
        for url, marker in [
            ('https://finance.sina.com.cn/roll/2026/a.shtml','海量资讯、精准解读，尽在新浪财经APP'),
            ('https://news.pedaily.cn/202610/123.shtml','Copyright 版权与免责声明'),
            ('https://www.infodocket.com/2025/article/','Filed under: Data Files, News')]:
            with self.subTest(url=url):
                doc=self.document(url,marker);original=copy.deepcopy(doc)
                result=analyze_research(doc)
                self.assertEqual([p['id'] for p in _paragraphs(doc)],['p3'])
                self.assertEqual({o['paragraph_id'] for o in result['quantitative_observations']},{'p3'})
                self.assertEqual(result['paragraph_extraction_scope']['excluded_paragraph_ids'],['p9','p12'])
                self.assertEqual(result['source']['document_sha256'],_sha(original))
                self.assertEqual(doc,original)

    def test_unrelated_host_or_quoted_discussion_does_not_truncate(self):
        for url,marker in [
            ('https://research.example/report','Copyright 版权与免责声明'),
            ('https://news.pedaily.cn/a','本文讨论 Copyright 版权与免责声明 对 AI 产业的影响。'),
            ('https://finance.sina.com.cn/a','文章以海量资讯、精准解读，尽在新浪财经APP作为例子。')]:
            with self.subTest(url=url):
                doc=self.document(url,marker)
                self.assertEqual(len(_paragraphs(doc)),3)
                self.assertIn('p12',{o['paragraph_id'] for o in analyze_research(doc)['quantitative_observations']})

    def test_markdown_fallback_ids_are_not_renumbered(self):
        doc={'url':'https://news.pedaily.cn/a','markdown':'AI 市场增长 20%。\n\n## Read Next 推荐阅读\n\nAI 公司融资 100 亿元。'}
        self.assertEqual(_paragraphs(doc),[{'id':'markdown-1','text':'AI 市场增长 20%。','kind':'p'}])

    def test_generated_summary_needs_matching_archive_dom_and_hash(self):
        text='AI 公司收入增长 20%，这是自动生成速览。'
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'raw.html'
            raw=('<div id="ai-summary">'+text+'</div><div class="article__content"><p>AI 原文收入增长 10%。</p></div>').encode()
            path.write_bytes(raw)
            doc={'url':'https://www.huxiu.com/article/1.html','title':'AI 产业研究','analysis_allowed':True,
                 'paragraphs':[{'id':'p1','text':text},{'id':'p8','text':'AI 原文收入增长 10%。'}],
                 'metadata':{'public_response_path':str(path),'response_sha256':hashlib.sha256(raw).hexdigest(),'response_encoding':'utf-8'}}
            original=copy.deepcopy(doc)
            with patch.object(research,'RESPONSE_ARCHIVE_ROOT',Path(directory)):
                result=analyze_research(doc)
                self.assertEqual(result['paragraph_extraction_scope']['generated_region_paragraph_ids'],['p1'])
                self.assertEqual({o['paragraph_id'] for o in result['observations']},{'p8'})
                self.assertEqual(doc,original)
                doc['metadata']['response_sha256']='a'*64
                self.assertEqual(len(_paragraphs(doc)),2)
                doc['metadata']['response_sha256']=hashlib.sha256(raw).hexdigest()
                path.write_bytes(b'<div>No generated summary</div>')
                self.assertEqual(len(_paragraphs(doc)),2)

    def test_generated_summary_cannot_read_outside_archive_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)/'allowed';root.mkdir()
            path=Path(directory)/'outside.html';raw=b'<div id="ai-summary">AI 20%</div>';path.write_bytes(raw)
            doc={'url':'https://www.huxiu.com/article/1.html','paragraphs':[{'id':'p1','text':'AI 20%'}],
                 'metadata':{'public_response_path':str(path),'response_sha256':hashlib.sha256(raw).hexdigest()}}
            with patch.object(research,'RESPONSE_ARCHIVE_ROOT',root):self.assertEqual(len(_paragraphs(doc)),1)

    def test_metadata_still_never_emits_body_claims(self):
        doc=self.document('https://finance.sina.com.cn/a','海量资讯、精准解读，尽在新浪财经APP')
        self.assertEqual(analyze_research(doc,metadata_only=True)['observations'],[])

if __name__=='__main__': unittest.main()
