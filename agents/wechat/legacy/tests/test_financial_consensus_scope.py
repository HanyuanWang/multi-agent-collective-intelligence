import unittest
from wi_quantitative_scope import _future_qualifies_value

class FinancialConsensusScopeGuards(unittest.TestCase):
 def test_actual_earnings_and_prior_period_preserve_whole_sentence(self):
  text='微软2025财年Q2营收696亿美元，市场预期688.4亿美元，上年同期620.2亿美元'
  self.assertFalse(_future_qualifies_value(text,'696亿美元'))
  self.assertFalse(_future_qualifies_value(text,'620.2亿美元'))
  self.assertTrue(_future_qualifies_value(text,'688.4亿美元'))
 def test_cloud_actual_and_consensus_are_distinct(self):
  text='第二财季云营收409亿美元，预期411亿美元'
  self.assertFalse(_future_qualifies_value(text,'409亿美元'))
  self.assertTrue(_future_qualifies_value(text,'411亿美元'))
 def test_governing_forecast_never_exempted(self):
  self.assertTrue(_future_qualifies_value('预计公司营收696亿美元，市场预期688.4亿美元','696亿美元'))
  self.assertTrue(_future_qualifies_value('未来营收696亿美元，市场预期688.4亿美元','696亿美元'))
 def test_forward_qualifier_after_consensus_still_blocks(self):
  self.assertTrue(_future_qualifies_value('公司营收696亿美元，市场预期688.4亿美元，将达到新高','696亿美元'))
 def test_same_numerical_consensus_not_exempted(self):
  self.assertTrue(_future_qualifies_value('公司营收696亿美元，市场预期696亿美元','696亿美元'))
 def test_different_unit_not_exempted(self):
  self.assertTrue(_future_qualifies_value('公司营收696亿元，市场预期688.4亿美元','696亿元'))
 def test_other_metric_not_exempted(self):
  self.assertTrue(_future_qualifies_value('公司订单696万份，市场预期688.4万份','696万份'))
 def test_not_earnings_consensus_clause_not_exempted(self):
  self.assertTrue(_future_qualifies_value('公司营收696亿美元，因为市场预期688.4亿美元','696亿美元'))
 def test_forecast_for_next_period_after_actual_not_exempted(self):
  self.assertTrue(_future_qualifies_value('公司营收696亿美元，预计下一季度688.4亿美元','696亿美元'))
 def test_profit_decimals_are_supported_without_altering_text(self):
  text='Q2净利润241.08亿美元，市场预期233.8亿美元，上年同期218.7亿美元'
  saved=text[:]
  self.assertFalse(_future_qualifies_value(text,'241.08亿美元'))
  self.assertFalse(_future_qualifies_value(text,'218.7亿美元'))
  self.assertTrue(_future_qualifies_value(text,'233.8亿美元'))
  self.assertEqual(text,saved)

if __name__=='__main__': unittest.main()
