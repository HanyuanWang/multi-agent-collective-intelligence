import sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from wi_source_attribution import resolve_attribution
class PublicationCreditTests(unittest.TestCase):
 def resolve(self,texts):
  return resolve_attribution({'source_url':'https://media.example.test/a','source_kind':'public_republication','document':{'paragraphs':[{'id':'p'+str(i+1),'kind':'p','text':t} for i,t in enumerate(texts)]}})
 def test_parenthesized_original_credit(self):
  a=self.resolve(['原标题','智东西（公众号：zhidxcom）']);self.assertEqual(a['reported_wechat_account_name'],'智东西');self.assertEqual(a['attribution_evidence'][0]['reported_wechat_id'],'zhidxcom')
 def test_pipe_original_credit(self):
  a=self.resolve(['林方舟 发自 凹非寺','量子位 | 公众号 QbitAI']);self.assertEqual(a['reported_wechat_account_name'],'量子位')
 def test_does_not_promote_reprint_to_wechat(self):
  a=self.resolve(['智东西（公众号：zhidxcom）']);self.assertEqual(a['attribution_status'],'NON_WECHAT');self.assertEqual(a['wechat_account_name'],'');self.assertIsNone(a['account_id']);self.assertFalse(a['fulltext_verification_implied']);self.assertEqual(a['actual_publisher'],'media.example.test')
 def test_mid_sentence_mention_is_not_credit(self):
  self.assertEqual(self.resolve(['用户说智东西（公众号：zhidxcom）值得关注。'])['reported_wechat_account_name'],'')
 def test_late_related_item_credit_is_not_origin(self):
  self.assertEqual(self.resolve(['正文']*24+['量子位 | 公众号 QbitAI'])['reported_wechat_account_name'],'')
 def test_invalid_account_token_is_not_proof(self):
  self.assertEqual(self.resolve(['智东西（公众号：https://unknown.test）'])['reported_wechat_account_name'],'')
 def test_ordinary_publication_name_is_not_enough(self):
  self.assertEqual(self.resolve(['量子位'])['reported_wechat_account_name'],'')
 def test_old_explicit_reprint_at_footer_still_works(self):
  a=self.resolve(['正文']*30+['本文来自微信公众号“铅笔道”（ID：pencilnews），作者：惜文。']);self.assertEqual(a['reported_wechat_account_name'],'铅笔道')
 def test_parenthesized_ascii_credit_and_no_stable_id(self):
  a=self.resolve(['智东西(公众号:zhidxcom)']);self.assertEqual(a['reported_wechat_account_name'],'智东西');self.assertIsNone(a['account_stable_id']);self.assertFalse(a['attribution_evidence'][0]['stable_identity_confirmed'])
 def test_header_timestamp_is_not_part_of_account_name(self):
  a=self.resolve(['本文来自微信公众号 铅笔道 更新于：2026-09-03']);self.assertEqual(a['reported_wechat_account_name'],'铅笔道');self.assertIn('更新于',a['attribution_evidence'][0]['quote'])
 def test_snippet_credit_is_not_read_article_attribution(self):
  a=resolve_attribution({'url':'https://media.example.test/a','metadata_only':True,'document':{'paragraphs':[{'id':'p1','text':'智东西（公众号：zhidxcom）'}]}});self.assertEqual(a['reported_wechat_account_name'],'');self.assertEqual(a['attribution_evidence'],[])
 def test_unknown_account_is_never_mapped_from_credit(self):
  a=self.resolve(['未知研究社 | 公众号 UnknownResearch']);self.assertEqual(a['reported_wechat_account_name'],'未知研究社');self.assertIsNone(a['account_id'])
if __name__=='__main__':unittest.main()
