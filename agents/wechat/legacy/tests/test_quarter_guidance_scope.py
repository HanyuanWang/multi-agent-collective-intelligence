import unittest
from wi_quantitative_scope import reviewed_claim_kind
from wi_research_quality import claim_kind

class QuarterGuidanceScopeGuards(unittest.TestCase):
 def kind(self,text,value,end,start=0,metric_type='revenue_arr_profit'):
  c={'outcome':'PRIMARY_DISCLOSURE_CONFIRMED','quantitative':{'value':value,'research_object':'Issuer Q3 reported results','measurement_basis':'Actual issuer report; future Q4 guidance separate','metric_type':metric_type},'metric_scope':{'text':text[start:end],'start':start,'end':end,'complete_delimited_clause':True,'interpretation':'ACTUAL_REPORTED_METRIC','scope_reason':'Complete original Q3 earnings prefix before explicit different-quarter guidance'}}
  return reviewed_claim_kind({'quote':text,'publisher':'Issuer','assertion_kind':'FORECAST'},c,claim_kind)
 def text(self):return '英特尔 2026 年第三季度财报显示，尽管公司当季营收同比增长 21%，达到 165.1 亿美元（现汇率约合 1,102.35 亿元人民币），但第四季度业绩指引低于市场预期，令投资者对其业务复苏前景产生担忧。'
 def test_exact_complete_q3_prefix_and_q4_guidance(self):
  t=self.text();end=t.index('，但');self.assertEqual(end,70)
  self.assertEqual(self.kind(t,'165.1 亿美元',end),'REPORTED_DISCLOSURE')
  self.assertEqual(self.kind(t,'21%',end),'REPORTED_DISCLOSURE')
 def test_governing_forecast_in_prefix_blocks(self):
  t=self.text().replace('当季营收','预计当季营收')
  with self.assertRaisesRegex(ValueError,'Forecast'):self.kind(t,'165.1 亿美元',t.index('，但'))
 def test_future_year_prefix_blocks(self):
  t=self.text().replace('尽管公司','明年尽管公司')
  with self.assertRaisesRegex(ValueError,'Forecast'):self.kind(t,'165.1 亿美元',t.index('，但'))
 def test_same_quarter_guidance_not_separate_period(self):
  t=self.text().replace('但第四季度','但第三季度')
  with self.assertRaisesRegex(ValueError,'truncate'):self.kind(t,'165.1 亿美元',t.index('，但'))
 def test_cannot_cut_before_unqualified_future(self):
  t='公司营收100亿元，预计全部由未来订单实现'
  with self.assertRaisesRegex(ValueError,'truncate'):self.kind(t,'100亿元',t.index('，'))
 def test_cannot_drop_prefix(self):
  t=self.text();start=t.index('尽管')
  with self.assertRaisesRegex(ValueError,'governing'):self.kind(t,'165.1 亿美元',t.index('，但'),start)
 def test_nonfinancial_result_not_admitted(self):
  t=self.text()
  with self.assertRaisesRegex(ValueError,'truncate'):self.kind(t,'21%',t.index('，但'),metric_type='model_performance')
 def test_not_a_reported_financial_statement(self):
  t=self.text().replace('财报显示','传言显示')
  with self.assertRaisesRegex(ValueError,'truncate'):self.kind(t,'165.1 亿美元',t.index('，但'))
 def test_expected_value_not_in_prefix(self):
  t=self.text().replace('低于市场预期','预期170 亿美元')
  with self.assertRaisesRegex(ValueError,'exactly one'):self.kind(t,'170 亿美元',t.index('，但'))
 def test_original_input_kept(self):
  t=self.text();original=t[:];self.kind(t,'165.1 亿美元',t.index('，但'));self.assertEqual(t,original)

if __name__=='__main__':unittest.main()
