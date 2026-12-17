import unittest
from verification_engine import amount_check,check_source,compact

class SourceChecks(unittest.TestCase):
 def test_valuation_not_funding(self):
  self.assertEqual(amount_check('5亿元','公司估值5亿元，完成5000万元融资')[0],'UNVERIFIED')
 def test_exact_value_not_vague(self):
  self.assertEqual(amount_check('4000万美元','公司完成近4000万美元融资')[0],'UNVERIFIED')
 def test_lower_bound_supported_by_exact_higher_value(self):
  self.assertEqual(amount_check('超4.5亿美元','完成4.55亿美元融资')[0],'SUPPORTED_BOUND')
 def test_approximate_higher_value_does_not_prove_bound(self):
  self.assertEqual(amount_check('超4.5亿美元','完成近4.55亿美元融资')[0],'UNVERIFIED')
 def test_currency_mismatch_does_not_pass(self):
  self.assertEqual(amount_check('4000万美元','完成4000万人民币融资')[0],'UNVERIFIED')
 def test_unspecified_yuan_not_dollars(self):
  self.assertEqual(amount_check('5亿元','完成5亿美元融资')[0],'UNVERIFIED')
 def test_cumulative_amount_is_not_single_round(self):
  self.assertEqual(amount_check('20亿元','本轮完成1亿元A轮融资；累计融资20亿元。')[0],'UNVERIFIED')
 def test_month_day_does_not_supply_year(self):
  checked,_=check_source({'subject':'甲科技','kind':'funding','fields':{'event_date_text':'4月10日'}},{'id':'source','content':'4月10日，甲科技公司宣布完成融资。'},{'authority':'media_original'})
  self.assertEqual(checked['event_date_text']['status'],'PARTIAL_DATE_WITHHELD')
 def test_relative_date_is_not_guessed(self):
  event={'subject':'甲科技','kind':'funding','fields':{'round':'A轮','status':'completed_claim','amount_text':'1亿元','event_date_text':'近日'}}
  checked,q=check_source(event,{'id':'source','content':'甲科技是一家AI公司，近日完成1亿元A轮融资。'},{'aliases':[],'authority':'media_original'})
  self.assertEqual(checked['event_date_text']['status'],'RELATIVE_DATE_WITHHELD')
 def test_agreement_does_not_prove_completion(self):
  event={'subject':'甲科技','kind':'funding','fields':{'status':'completed_claim'}}
  checked,q=check_source(event,{'id':'source','content':'甲科技公司签署融资协议，交割条件尚未满足。'},{'aliases':[],'authority':'issuer_filing'})
  self.assertEqual(checked['status']['status'],'COMPLETION_UNCONFIRMED')
 def test_completed_headline_cannot_override_ongoing_financing_body(self):
  checked,_=check_source({'subject':'甲科技','kind':'funding','fields':{'status':'completed_claim'}},{'id':'source','content':'甲科技公司完成融资。正文披露目前该融资还在进行中。'},{'authority':'media_original'})
  self.assertEqual(checked['status']['status'],'COMPLETION_UNCONFIRMED')
  self.assertIn('conflict',checked['status'])

if __name__=='__main__':unittest.main()
