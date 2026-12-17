import sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from wi_acquisition import parse_document
class ExplicitAINewsDigestTests(unittest.TestCase):
 def markup(self,footer='本内容由 AI 生成，仅供参考，请注意甄别'):
  return '<title>AI日报</title><article><h2>AI日报</h2><div class="art"><h4 class="a-title">某新闻</h4><p class="a-body">普通新闻导语</p><details class="a-read"><summary class="a-badge">AI 解读</summary><div class="a-an"><p>解释性生成文字。</p><p class="an-mark">'+footer+'</p></div></details><a class="a-link" href="https://example.org/primary">原文 ↗</a></div></article>'
 def test_marked_digest_not_original_fulltext_but_leads_and_text_retained(self):
  d=parse_document(self.markup(),'https://aicxd.com/ai-hot/daily/2026-09-12','official')
  self.assertEqual(d['integrity_status'],'PARTIAL_CONTENT');self.assertFalse(d['analysis_allowed'])
  self.assertEqual(d['metadata']['completeness_scope'],'PUBLISHER_AI_NEWS_DIGEST')
  self.assertTrue(any('普通新闻导语' in p['text'] for p in d['paragraphs']))
  self.assertTrue(any(x['url']=='https://example.org/primary' for x in d['links']))
 def test_authored_article_on_other_site_not_demoted_by_discussion(self):
  d=parse_document(self.markup(),'https://example.org/research/one','official')
  self.assertTrue(d['analysis_allowed'])
 def test_unmarked_ordinary_report_on_same_site_not_keyword_filtered(self):
  d=parse_document(self.markup('作者讨论AI生成内容的风险。'),'https://aicxd.com/ai-hot/daily/2026-09-12','official')
  self.assertTrue(d['analysis_allowed'])
if __name__=='__main__':unittest.main()
