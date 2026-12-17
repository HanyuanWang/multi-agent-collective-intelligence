"""Exact real institution profiles must not become complete article bodies."""
from pathlib import Path
import sys,json,importlib.util,unittest
from bs4 import BeautifulSoup
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_acquisition as ac
B=ROOT/'acceptance/quantitative-all-5138-20261106/alextang-review/institution-directory-scope-fix-v1'
spec=importlib.util.spec_from_file_location('acquisition_before_institution_scope',B/'wi_acquisition.before-institution-directory-scope-fix.py');old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
def fixture(n):
 a=json.loads((B/('source'+str(n)+'-complete-preimage-v1.json')).read_text('utf8'))['article'];return a,(ROOT/'runtime/public-responses'/(a['document']['metadata']['response_sha256']+'.html')).read_text('utf8')
class InstitutionProfileBoundaries(unittest.TestCase):
 def test_real_uniquebase_profile_preserves_all_content(self):self._real(0)
 def test_real_svtr_profile_preserves_all_content(self):self._real(1)
 def _real(self,n):
  a,h=fixture(n);prior=old.parse_document(h,a['url'],a['document']['source_kind']);now=ac.parse_document(h,a['url'],a['document']['source_kind']);self.assertTrue(prior['analysis_allowed']);self.assertFalse(now['analysis_allowed']);self.assertEqual(now['integrity_status'],'PARTIAL_CONTENT');self.assertEqual(now['metadata']['completeness_scope'],'INSTITUTION_PROFILE_DIRECTORY')
  for k in ['paragraphs','links','markdown','html','tables','assets','content_hash']:self.assertEqual(prior[k],now[k],k)
 def test_other_hosts_do_not_inherit_rule(self):
  for i in range(2):
   a,h=fixture(i);u='https://ordinary.example'+__import__('urllib.parse',fromlist=['urlsplit']).urlsplit(a['url']).path;self.assertEqual(ac._institution_profile_directory(BeautifulSoup(h,'html.parser'),u),{})
 def test_other_paths_do_not_inherit_rule(self):
  for i in range(2):
   a,h=fixture(i);u=a['url'].rsplit('/',1)[0]+'/real-investment-interview';self.assertEqual(ac._institution_profile_directory(BeautifulSoup(h,'html.parser'),u),{})
 def test_unique_exact_route_without_record_marker(self):
  a,h=fixture(0);sp=BeautifulSoup(h,'html.parser');sp.select_one('span.record-id').decompose();self.assertEqual(ac._institution_profile_directory(sp,a['url']),{})
 def test_unique_exact_route_without_overview_heading(self):
  a,h=fixture(0);sp=BeautifulSoup(h,'html.parser');next(z for z in sp.select('h2')if z.get_text()=='机构概览').decompose();self.assertEqual(ac._institution_profile_directory(sp,a['url']),{})
 def test_svtr_without_claim_href_is_not_proven(self):
  a,h=fixture(1);sp=BeautifulSoup(h,'html.parser');sp.select_one('a[href^="/claim/org/"]')['href']='/ordinary/story';self.assertEqual(ac._institution_profile_directory(sp,a['url']),{})
 def test_svtr_without_claim_description_is_not_proven(self):
  a,h=fixture(1);sp=BeautifulSoup(h,'html.parser');del sp.select_one('a[href^="/claim/org/"]')['title'];self.assertEqual(ac._institution_profile_directory(sp,a['url']),{})
 def test_svtr_claim_in_quote_does_not_classify_article(self):
  a,h=fixture(1);sp=BeautifulSoup(h,'html.parser');sp.select_one('a[href^="/claim/org/"]').wrap(sp.new_tag('blockquote'));self.assertEqual(ac._institution_profile_directory(sp,a['url']),{})
 def test_svtr_without_related_content_marker(self):
  a,h=fixture(1);sp=BeautifulSoup(h,'html.parser');next(z for z in sp.select('h2')if z.get_text()=='相关内容（来自创投评）').decompose();self.assertEqual(ac._institution_profile_directory(sp,a['url']),{})
 def test_keyword_mentions_inside_real_article_remain_complete(self):
  html='<title>Institution analysis</title><article><h1>Research</h1><p>我们研究机构档案、认领档案和SVTR市场位置。</p><p>这是一篇完整研究正文，引用相关内容并比较资本市场。</p></article>'
  for url in ['https://uniquebase.cn/institutions/UB-I001','https://svtr.ai/orgs/shunwei-capital','https://other.example/report']:
   now=ac.parse_document(html,url,'official');self.assertTrue(now['analysis_allowed']);self.assertNotIn('completeness_scope',now['metadata'])
 def test_imported_text_without_DOM_not_classified_by_keyword(self):
  now=ac.parse_document('机构档案\n\n机构概览与SVTR 市场位置，本文研究方法。','https://uniquebase.cn/institutions/UB-I001','official','markdown');self.assertTrue(now['analysis_allowed']);self.assertNotIn('completeness_scope',now['metadata'])
if __name__=='__main__':unittest.main()
