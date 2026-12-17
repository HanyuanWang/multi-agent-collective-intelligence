import sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_acquisition as a
class GeneratedAssistantParserTests(unittest.TestCase):
 def parse(self,fragment):
  return a.parse_document('<html><head><title>AI industry technical study</title></head><body><article><h1>AI industry technical study</h1>'+fragment+'</article></body></html>','https://publisher.example.test/research','public')
 def body(self):return '<p>'+('AI Agent research compares inference costs and model quality using original published evidence. '*14)+'</p>'
 def text(self,d):return '\n'.join(p['text'] for p in d.get('paragraphs',[]))
 def test_exact_publisher_generated_component_excluded(self):
  d=self.parse(self.body()+'<div id="newsaiinvestor" class="newsaiinvestor"><h3>AI Assistant</h3><div class="newsai"><p>SIDEBAR_GENERATED_ONLY 999 million revenue.</p></div></div>')
  self.assertNotIn('SIDEBAR_GENERATED_ONLY',self.text(d));self.assertIn('original published evidence',self.text(d));self.assertEqual(d['metadata']['generated_assistant_regions_removed_from_body'],1)
 def test_nested_duplicate_known_components_removed_as_single_root(self):
  d=self.parse(self.body()+'<div id="newsaiinvestor"><div class="newsaiinvestor"><p>SIDEBAR_GENERATED_ONLY</p></div></div>')
  self.assertNotIn('SIDEBAR_GENERATED_ONLY',self.text(d));self.assertEqual(d['metadata']['generated_assistant_regions_removed_from_body'],1)
 def test_authored_discussion_of_AI_assistants_not_keyword_filtered(self):
  d=self.parse(self.body()+'<p>The author evaluates AI 阅读助手 with reproducible public technical evidence.</p>')
  self.assertIn('AI 阅读助手',self.text(d));self.assertEqual(d['metadata']['generated_assistant_regions_removed_from_body'],0)
 def test_ordinary_research_aside_is_retained(self):
  d=self.parse(self.body()+'<aside><p>RESEARCH_METHOD_NOTE: the denominator excludes hardware sales.</p></aside>')
  self.assertIn('RESEARCH_METHOD_NOTE',self.text(d));self.assertEqual(d['metadata']['generated_assistant_regions_removed_from_body'],0)
 def test_assistant_html_does_not_survive_in_readable_article_fragment(self):
  d=self.parse(self.body()+'<div class="newsaiinvestor"><p>SIDEBAR_GENERATED_ONLY</p></div>')
  self.assertNotIn('SIDEBAR_GENERATED_ONLY',d.get('html',''));self.assertNotIn('SIDEBAR_GENERATED_ONLY',d.get('markdown',''))
if __name__=='__main__':unittest.main()
