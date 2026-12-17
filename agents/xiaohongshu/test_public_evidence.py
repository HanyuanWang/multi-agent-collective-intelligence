import unittest
from public_evidence_review import money_signature,round_signature

class PublicEvidenceTests(unittest.TestCase):
 def test_chinese_and_english_money_equivalence(self):
  self.assertEqual(money_signature('5200 万美元'),money_signature('$52 million'))
  self.assertEqual(money_signature('$52M'),money_signature('$52 million'))
 def test_missing_or_different_currency_never_matches(self):
  self.assertIsNone(money_signature('数千万元'))
  self.assertNotEqual(money_signature('5200万美元'),money_signature('5200万人民币'))
 def test_seed_and_angel_not_same_round(self):
  self.assertEqual(round_signature('种子轮'),round_signature('seed funding'))
  self.assertNotEqual(round_signature('天使轮'),round_signature('seed funding'))

 def test_plus_rounds_are_distinct(self):
  self.assertNotEqual(round_signature('A+轮'),round_signature('A轮'))
  self.assertNotEqual(round_signature('B++轮'),round_signature('B+轮'))
 def test_pre_a_is_not_a(self):
  self.assertNotEqual(round_signature('Pre-A轮'),round_signature('A轮'))
  self.assertEqual(round_signature('PreA轮'),round_signature('Pre-A'))
 def test_seed_plus_is_not_seed(self):
  self.assertNotEqual(round_signature('种子+轮'),round_signature('种子轮'))
 def test_round_group_is_not_one_of_its_components(self):
  self.assertNotEqual(round_signature('天使轮及天使+轮'),round_signature('天使+轮'))
 def test_english_round_plus_matches_chinese(self):
  self.assertEqual(round_signature('Series B+'),round_signature('B+轮'))

 def test_rounds_embedded_without_spaces_are_identified(self):
  self.assertEqual(round_signature('公司完成Pre-A轮融资'),round_signature('Pre-A'))
  self.assertEqual(round_signature('公司完成Series B+融资'),round_signature('B+轮'))
