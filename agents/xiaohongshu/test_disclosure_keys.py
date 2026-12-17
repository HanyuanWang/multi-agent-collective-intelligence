import pg_store
import unittest
from disclosure_keys import disclosure_anchor
class DisclosureIdentityTests(unittest.TestCase):
 def test_amount_format_and_title_variants_share_one_disclosure(self):
  url='https://fish.audio/blog/funding'
  self.assertEqual(disclosure_anchor('Fish Audio',url,'Fish Audio raised $52M in seed funding.'),disclosure_anchor('FishAudio',url,'We announce $52 million in seed funding for Fish Audio.'))
 def test_article_date_does_not_duplicate_same_disclosure(self):
  a='亿格云宣布完成近亿元人民币B+轮融资。'
  self.assertEqual(disclosure_anchor('亿格云','https://example.org/primary',a),disclosure_anchor('亿格云','https://example.org/primary','2026年9月14日，'+a))
 def test_rounds_remain_separate(self):
  self.assertNotEqual(disclosure_anchor('公司','https://example.org/post','公司完成近亿元A轮融资'),disclosure_anchor('公司','https://example.org/post','公司完成近亿元A+轮融资'))
 def test_companies_in_same_roundup_are_not_merged(self):
  self.assertNotEqual(disclosure_anchor('甲公司','https://example.org/post','甲公司完成近亿元A轮融资'),disclosure_anchor('乙公司','https://example.org/post','乙公司完成近亿元A轮融资'))
 def test_different_primary_pages_require_separate_review(self):
  self.assertNotEqual(disclosure_anchor('公司','https://example.org/one','公司完成A轮融资'),disclosure_anchor('公司','https://example.org/two','公司完成A轮融资'))
