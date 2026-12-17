"""Attribution boundary tests, with no network requests or production writes."""
import base64,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from wi_source_attribution import resolve_attribution,safe_url,attach_sources

class AttributionTests(unittest.TestCase):
 def setUp(self):
  self.member={'id':'scope-id','account_name':'真实公众号','stable_id':'MP_WXS_1234567890',
   'identity_status':'ACCOUNT_ID_KNOWN_OFFICIAL_RELATION_PENDING',
   'identity_evidence':{'recorded_basis':'Recorded authenticated book/info, historical'}}
  self.url='https://mp.weixin.qq.com/s?__biz='+base64.b64encode(b'1234567890').decode()+'&mid=7&idx=1'
 def resolve(self,row,**kwargs): return resolve_attribution(row,members=[self.member],**kwargs)
 def test_search_hint_never_confirms(self):
  result=self.resolve({'url':'https://media.example/a','publisher':'真实公众号','metadata_only':True,'source_kind':'public_republication','account_id':'scope-id','account_name_hint':'真实公众号'})
  self.assertEqual(result['attribution_status'],'NON_WECHAT');self.assertEqual(result['wechat_account_name'],'');self.assertIsNone(result['account_id'])
  self.assertEqual(result['actual_publisher'],'media.example')
 def test_known_link_matches_historical_identity_without_fulltext_claim(self):
  result=self.resolve({'url':self.url,'metadata_only':True,'source_kind':'wechat'})
  self.assertEqual(result['attribution_status'],'CONFIRMED');self.assertEqual(result['wechat_account_name'],'真实公众号')
  self.assertFalse(result['current_official_identity_verified']);self.assertFalse(result['fulltext_verification_implied'])
  self.assertEqual(result['official_subject_relation_status'],'ACCOUNT_ID_KNOWN_OFFICIAL_RELATION_PENDING')
 def test_configured_id_without_basis_never_confirms(self):
  member={**self.member,'identity_evidence':{}}
  result=resolve_attribution({'url':self.url,'source_kind':'wechat'},members=[member])
  self.assertEqual(result['attribution_status'],'PENDING')
 def test_unknown_short_link_is_pending_despite_query_hint(self):
  result=self.resolve({'url':'https://mp.weixin.qq.com/s/short','source_kind':'wechat','publisher':'真实公众号','account_id':'scope-id','metadata_only':True})
  self.assertEqual(result['attribution_status'],'PENDING');self.assertEqual(result['wechat_account_name'],'')
 def test_source_disclosed_requires_article_metadata(self):
  result=self.resolve({'url':'https://mp.weixin.qq.com/s/short','source_kind':'wechat','document':{'publisher':'公开披露名称','metadata':{'wechat_biz':'not-mapped'}}})
  self.assertEqual(result['attribution_status'],'SOURCE_DISCLOSED');self.assertEqual(result['wechat_account_name'],'公开披露名称')
 def test_conflicting_name_is_pending(self):
  result=self.resolve({'url':self.url,'source_kind':'wechat','document':{'publisher':'另一个公众号','metadata':{'wechat_biz':'something'}}})
  self.assertEqual(result['attribution_status'],'PENDING');self.assertEqual(result['wechat_account_name'],'')
  self.assertIn('publisher_name_conflict',[x['kind'] for x in result['attribution_evidence']])
 def test_mirror_with_original_link_remains_non_wechat(self):
  result=self.resolve({'url':'https://official.example/a','source_kind':'official','document':{'publisher':'机构官网','metadata':{'original_wechat_url':self.url}}})
  self.assertEqual(result['attribution_status'],'NON_WECHAT');self.assertEqual(result['wechat_account_name'],'')
  self.assertEqual(result['reported_wechat_account_name'],'真实公众号');self.assertEqual(result['actual_publisher'],'official.example');self.assertEqual(result['reported_publisher'],'机构官网')
  self.assertEqual(result['acquisition_source_type'],'OFFICIAL_WEBSITE')
 def test_authenticated_book_evidence_matches_article(self):
  result=self.resolve({'url':'https://weread.qq.com/web/mp/content?reviewId=some','source_kind':'wechat','document':{'publisher':'真实公众号','metadata':{'authenticated_read':True,'weread_book_id':'MP_WXS_1234567890','weread_review_id':'MP_WXS_1234567890_review'}}})
  self.assertEqual(result['attribution_status'],'CONFIRMED')
 def test_book_id_alone_does_not_confirm(self):
  result=self.resolve({'url':'https://weread.qq.com/web/mp/content','source_kind':'wechat','document':{'metadata':{'weread_book_id':'MP_WXS_1234567890'}}})
  self.assertEqual(result['attribution_status'],'PENDING')
 def test_explicit_reprint_account_retains_quote(self):
  result=self.resolve({'url':'https://media.example/a','source_kind':'public_republication','document':{'paragraphs':[{'id':'p7','text':'本文转载自微信公众号：真实公众号'}]}})
  self.assertEqual(result['attribution_status'],'NON_WECHAT');self.assertEqual(result['reported_wechat_account_name'],'真实公众号')
  self.assertEqual(result['attribution_evidence'][0]['location'],'p7')
 def test_ordinary_account_mention_is_not_attribution(self):
  result=self.resolve({'url':'https://media.example/a','document':{'paragraphs':[{'id':'p1','text':'业内人士认为，微信公众号真实公众号是优秀的案例。'}]}})
  self.assertEqual(result['reported_wechat_account_name'],'')
 def test_sensitive_url_values_are_removed(self):
  value=safe_url(self.url+'&access_token=DO_NOT_SAVE&xsec_token=DO_NOT_SAVE#secret')
  self.assertNotIn('DO_NOT_SAVE',value);self.assertNotIn('secret',value);self.assertIn('__biz=',value)
  self.assertEqual(safe_url('file:///private'), '')
 def test_ambiguous_same_identifier_never_confirms(self):
  result=resolve_attribution({'url':self.url,'source_kind':'wechat'},members=[self.member,{**self.member,'account_name':'冲突名称'}])
  self.assertEqual(result['attribution_status'],'PENDING')
 def test_non_wechat_publisher_hint_is_only_reported(self):
  result=self.resolve({'url':'https://media.example/a','source_kind':'public_republication','document':{'publisher':'不可靠搜索提示','metadata':{'provider':'public_url'}}})
  self.assertEqual(result['actual_publisher'],'media.example');self.assertEqual(result['reported_publisher'],'不可靠搜索提示')
 def test_registered_site_is_actual_site_publisher_without_wechat_assumption(self):
  result=self.resolve({'url':'https://official.example/a','source_kind':'official'},sources=[{'name':'登记机构','kind':'official','url':'https://official.example'}])
  self.assertEqual(result['actual_publisher'],'登记机构');self.assertEqual(result['wechat_account_name'],'')
 def test_missing_immutable_version_does_not_inherit_current_identity(self):
  from unittest.mock import patch
  import wi_source_attribution as module
  row={'article_id':'article-id','article_version':1,'source_url':'https://old.example/a','source_kind':'official'}
  current={'id':'article-id','version':2,'url':self.url,'publisher':'真实公众号','source_kind':'wechat','document':{'metadata':{'wechat_biz':'something'},'publisher':'真实公众号'}}
  with patch.object(module,'_load_context',return_value=([row],[self.member],[],{'article-id':current},{},{})):
   result=module.attach_sources([row],conn=object())[0]['source_attribution']
  self.assertEqual(result['source_url'],'https://old.example/a');self.assertEqual(result['attribution_status'],'NON_WECHAT')
  self.assertEqual(result['wechat_account_name'],'');self.assertEqual(result['reported_publisher'],'')
 def test_empty_batch_does_not_open_database(self): self.assertEqual(attach_sources([]),[])

if __name__=='__main__':unittest.main()
