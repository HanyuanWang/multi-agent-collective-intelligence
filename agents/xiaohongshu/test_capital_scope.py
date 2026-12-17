import unittest
from durable_pipeline import clean_fields
class Tests(unittest.TestCase):
 def test_identical_qualitative_amount_does_not_need_invented_number(self):
  from verification_engine import amount_check
  self.assertEqual(amount_check('近亿元人民币','公司完成近亿元人民币B+轮融资'),('SUPPORTED','近亿元人民币'))
  self.assertEqual(amount_check('近亿元人民币','公司估值近亿元人民币')[0],'UNVERIFIED')
  self.assertEqual(amount_check('近亿元人民币','公司完成近亿元美元融资')[0],'UNVERIFIED')
 def test_registered_capital_not_financing(self):
  q='公司发生工商变更，注册资本从100万元增加到127.3万元'
  result=clean_fields({'amount_text':'127.3万元','currency':'元','status':'completed_claim'},q)
  self.assertNotIn('amount_text',result);self.assertNotIn('currency',result);self.assertEqual(result['status'],'unknown')
 def test_explicit_separate_financing_preserved(self):
  q='公司注册资本100万元，完成5000万元人民币融资'
  result=clean_fields({'amount_text':'5000万元人民币','status':'completed_claim'},q)
  self.assertEqual(result['amount_text'],'5000万元人民币');self.assertEqual(result['status'],'completed_claim')
