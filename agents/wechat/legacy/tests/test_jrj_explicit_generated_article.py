import unittest
from pathlib import Path
from wi_acquisition import parse_document
MARK='市场有风险，投资需谨慎。本文为AI基于第三方数据生成，仅供参考，不构成个人投资建议。'
class JRJDeclaredGeneratedArticle(unittest.TestCase):
 def page(self,marker=MARK,wrapper=''):
  marker=('<blockquote><p>'+marker+'</p></blockquote>') if wrapper else '<p>'+marker+'</p>'
  return '<html><title>AI行业报道</title><div class="article_content"><p>AI行业公开研究与技术发展，保留真实正文与原始链接。</p><p>第二段完整正文，并非界面验证。</p>'+marker+'</div></html>'
 def parse(self,html,url='https://finance.jrj.com.cn/2026/07/09100457744994.shtml'):return parse_document(html,url,'official')
 def test_explicit_marker_demotes_only_evidence_permission(self):
  d=self.parse(self.page());self.assertFalse(d['analysis_allowed']);self.assertEqual(d['integrity_status'],'PARTIAL_CONTENT')
  self.assertEqual(d['metadata']['completeness_scope'],'PUBLISHER_DECLARED_AI_ARTICLE');self.assertIn(MARK,d['markdown'])
 def test_unmarked_human_article_remains(self):self.assertTrue(self.parse(self.page('作者讨论AI在产业中的作用。'))['analysis_allowed'])
 def test_quoted_marker_is_not_article_generation(self):self.assertTrue(self.parse(self.page(wrapper='blockquote'))['analysis_allowed'])
 def test_other_domain_not_demoted(self):self.assertTrue(self.parse(self.page().replace('<div class="article_content">','<article><div class="article_content">').replace('</div></html>','</div></article></html>'),'https://example.org/research/one')['analysis_allowed'])
 def test_near_match_not_generic_ai_keyword_filter(self):self.assertTrue(self.parse(self.page('本文讨论AI基于第三方数据生成的内容风险。'))['analysis_allowed'])
 def test_real_preserved_response(self):
  p=Path('runtime/public-responses/f31bf59730d9f96d909d648fcb0703704af66b70f66059ddc1eaad54ac8b393f.html')
  d=self.parse(p.read_text('utf-8'));self.assertFalse(d['analysis_allowed']);self.assertIn('900万',d['markdown']);self.assertTrue(any(x['text']==MARK for x in d['paragraphs']));self.assertIn('200万个',d['markdown'])
if __name__=='__main__':unittest.main()
