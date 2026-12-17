import unittest
from wi_quantitative_scope import _future_qualifies_value

class FinancialAnalystComparisonGuards(unittest.TestCase):
 def test_reported_eps_before_wall_street_consensus(self):
  t='Alphabet 第三季度每股净利润为 2.12 美元，远低于华尔街预期的 2.99 美元'
  self.assertFalse(_future_qualifies_value(t,'2.12 美元'));self.assertTrue(_future_qualifies_value(t,'2.99 美元'))
 def test_two_actual_and_two_consensus_values(self):
  t='谷歌云营收 307 亿美元、利润 111 亿美元，均高于分析师预期的 291 亿美元和 98 亿美元'
  for v in ['307 亿美元','111 亿美元']:self.assertFalse(_future_qualifies_value(t,v),v)
  for v in ['291 亿美元','98 亿美元']:self.assertTrue(_future_qualifies_value(t,v),v)
 def test_second_consensus_after_plain_comparator_is_not_actual(self):
  t='谷歌云营收307亿美元，高于预期的291亿美元和98亿美元'
  self.assertTrue(_future_qualifies_value(t,'291亿美元'));self.assertTrue(_future_qualifies_value(t,'98亿美元'))
 def test_no_numerical_consensus_needed_to_identify_actual_prefix(self):
  self.assertFalse(_future_qualifies_value('YouTube 广告营收 112 亿美元，也低于预期','112 亿美元'))
 def test_analyst_forecast_comparison(self):
  t='第三季度不含合作伙伴分成的营收为1112亿美元，低于分析师预测'
  self.assertFalse(_future_qualifies_value(t,'1112亿美元'))
 def test_governing_forecast_and_other_future_tokens_remain(self):
  for t in ['预计每股收益为2.12美元，低于华尔街预期2.99美元','明年营收307亿美元，高于分析师预期291亿美元','公司营收307亿美元，预计将低于分析师预期291亿美元']:
   value='2.12美元' if '2.12' in t else '307亿美元';self.assertTrue(_future_qualifies_value(t,value),t)
 def test_forecast_before_target_cannot_be_rebound(self):
  self.assertTrue(_future_qualifies_value('低于分析师预期的每股收益2.12美元','2.12美元'))
 def test_nonfinancial_ambiguous_metric_not_exempted(self):
  self.assertTrue(_future_qualifies_value('准确率为90%，高于分析师预期80%','90%'))

if __name__=='__main__':unittest.main()
