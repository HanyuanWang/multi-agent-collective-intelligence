import unittest
from ama_source_guard import validate_source,is_unavailable_redirect

BASE='https://www.xiaohongshu.com'
class SourceGuardTests(unittest.TestCase):
 def test_encoded_keyword_and_sort(self):
  validate_source('keyword',BASE+'/search_result?keyword=AI%20%E5%88%9B%E4%B8%9A',BASE+'/search_result?keyword=ai+%E5%88%9B%E4%B8%9A&sort=time')
 def test_different_keyword_rejected(self):
  with self.assertRaisesRegex(ValueError,'SOURCE_QUERY_MISMATCH'):validate_source('keyword',BASE+'/search_result?keyword=AI+AMA',BASE+'/search_result?keyword=AI')
 def test_homepage_is_not_search_results(self):
  with self.assertRaises(ValueError):validate_source('keyword',BASE+'/search_result?keyword=AMA',BASE+'/explore')
 def test_same_profile_with_new_query(self):
  validate_source('account',BASE+'/user/profile/abc?xsec_source=pc_note',BASE+'/user/profile/abc?source=profile')
 def test_another_profile_rejected(self):
  with self.assertRaisesRegex(ValueError,'SOURCE_ACCOUNT_MISMATCH'):validate_source('account',BASE+'/user/profile/abc',BASE+'/user/profile/def')
 def test_unavailable_redirect(self):
  with self.assertRaisesRegex(ValueError,'SOURCE_UNAVAILABLE_404_REDIRECT'):validate_source('account',BASE+'/user/profile/abc',BASE+'/explore?source=404')
  self.assertFalse(is_unavailable_redirect(BASE+'/security?source=404'))
 def test_external_host_rejected(self):
  with self.assertRaises(ValueError):validate_source('keyword',BASE+'/search_result?keyword=AMA','https://example.com/search_result?keyword=AMA')

class NavigationCleanupTests(unittest.TestCase):
 def test_timeout_keeps_evidence_and_closes_only_created_page(self):
  import ama_campaign as a
  from unittest.mock import patch,MagicMock
  page=MagicMock();page.tab={'id':'test-created-tab'};page.navigate.side_effect=TimeoutError('VISIBLE_CONTENT_TIMEOUT');page.evaluate.return_value=BASE+'/explore?source=404'
  cursor={}
  with patch.object(a,'CDP',return_value=page):
   with self.assertRaisesRegex(ValueError,'SOURCE_UNAVAILABLE_404_REDIRECT'):a.page_for(cursor,BASE+'/explore/abc','#detail-desc')
  page.close.assert_called_once();self.assertEqual(cursor['navigation_failure']['url'],BASE+'/explore?source=404')
 def test_verification_page_stays_open(self):
  import ama_campaign as a
  from unittest.mock import patch,MagicMock
  page=MagicMock();page.tab={'id':'test-created-tab'};page.navigate.side_effect=a.BrowserBlocked('CAPTCHA_OR_SECURITY_CHECK')
  with patch.object(a,'CDP',return_value=page):
   with self.assertRaises(a.BrowserBlocked):a.page_for({},BASE+'/explore/abc','#detail-desc')
  page.close.assert_not_called();page.call.assert_called_once_with('Page.bringToFront')
if __name__=='__main__':unittest.main()
