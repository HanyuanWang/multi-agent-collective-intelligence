import unittest,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from wi_quantitative_scope import reviewed_claim_kind
from wi_research_quality import claim_kind
class ScopedMetricGuards(unittest.TestCase):
 def case(self,quote,value,start=0,end=None):
  end=len(quote) if end is None else end
  return {'outcome':'PRIMARY_DISCLOSURE_CONFIRMED','quantitative':{'value':value,'research_object':'Explicit reported metric and period','measurement_basis':'Actual report; adjacent guidance remains separate'},'metric_scope':{'text':quote[start:end],'start':start,'end':end,'complete_delimited_clause':True,'scope_reason':'Full original clause with actual primary report evidence','interpretation':'ACTUAL_REPORTED_METRIC'}}
 def kind(self,quote,c):return reviewed_claim_kind({'quote':quote,'assertion_kind':'FORECAST','publisher':'Issuer'},c,claim_kind)
 def test_actual_prefix_future_other_clause(self):
  t='公司2025年营收100亿元；预计2026年营收200亿元。';c=self.case(t,'100亿元',end=t.index('；'));self.assertEqual(self.kind(t,c),'REPORTED_DISCLOSURE')
 def test_actual_other_complete_clause(self):
  t='预计2027年营收80亿元；2025年报告期实际营收50亿元。';start=t.index('；')+1;c=self.case(t,'50亿元',start,t.index('。'));self.assertEqual(self.kind(t,c),'REPORTED_DISCLOSURE')
 def test_future_value_cannot_promote(self):
  t='预计2026年营收200亿元；其他内容。';c=self.case(t,'200亿元',end=t.index('；'))
  with self.assertRaisesRegex(ValueError,'Forecast'):self.kind(t,c)
 def test_cannot_strip_governing_forecast(self):
  t='预计公司营收200亿元；其他内容。';c=self.case(t,'200亿元',start=2,end=t.index('；'))
  with self.assertRaisesRegex(ValueError,'governing'):self.kind(t,c)
 def test_comparison_actual_value_retains_expected_comparator(self):
  t='资本开支452亿元（低于预期507亿元）；未来业务。';c=self.case(t,'452亿元',end=t.index('；'));self.assertEqual(self.kind(t,c),'REPORTED_DISCLOSURE');self.assertIn('预期507',c['metric_scope']['text'])
 def test_comparison_expected_value_not_actual(self):
  t='资本开支452亿元（低于预期507亿元）；未来业务。';c=self.case(t,'507亿元',end=t.index('；'))
  with self.assertRaisesRegex(ValueError,'Forecast'):self.kind(t,c)
 def test_cannot_truncate_qualifier_after_comma(self):
  t='收入100亿元，预计全部由未来订单实现；其他内容。';c=self.case(t,'100亿元',end=t.index('，'))
  with self.assertRaisesRegex(ValueError,'truncate'):self.kind(t,c)
 def test_duplicate_value_not_rebound(self):
  t='收入100亿元、资产100亿元；其他内容。';c=self.case(t,'100亿元',end=t.index('；'))
  with self.assertRaisesRegex(ValueError,'exactly one'):self.kind(t,c)
 def test_scope_not_for_failed_or_unverified_cases(self):
  t='公司营收100亿元；其他。';c=self.case(t,'100亿元',end=t.index('；'));c['outcome']='UNVERIFIED'
  with self.assertRaises(ValueError):self.kind(t,c)
 def test_original_row_and_evidence_unchanged(self):
  t='公司营收100亿元；预计下一季200亿元。';row={'quote':t,'assertion_kind':'FORECAST','publisher':'Issuer'};original=dict(row);c=self.case(t,'100亿元',end=t.index('；'));reviewed_claim_kind(row,c,claim_kind);self.assertEqual(row,original)
 def test_value_must_belong_to_scope(self):
  t='公司营收100亿元；预计下一季200亿元。';c=self.case(t,'200亿元',end=t.index('；'))
  with self.assertRaisesRegex(ValueError,'exactly one'):self.kind(t,c)
class ParenthesizedComparisonGuards(ScopedMetricGuards):
 def test_actual_outside_lseg_expected_number(self):
  t='营收1275.8亿元同比25%（LSEG预期1282亿元）；其他内容。';c=self.case(t,'1275.8亿元',end=t.index('；'));self.assertEqual(self.kind(t,c),'REPORTED_DISCLOSURE')
 def test_expected_inside_parenthesis_still_not_actual(self):
  t='营收1275.8亿元（LSEG预期1282亿元）；其他内容。';c=self.case(t,'1282亿元',end=t.index('；'))
  with self.assertRaisesRegex(ValueError,'Forecast'):self.kind(t,c)
 def test_governing_forecast_is_not_erased_by_parenthesis(self):
  t='预计营收100亿元（预期120亿元）；其他内容。';c=self.case(t,'100亿元',end=t.index('；'))
  with self.assertRaisesRegex(ValueError,'Forecast'):self.kind(t,c)
 def test_future_main_value_not_promoted(self):
  t='未来营收100亿元（预期120亿元）；其他内容。';c=self.case(t,'100亿元',end=t.index('；'))
  with self.assertRaisesRegex(ValueError,'Forecast'):self.kind(t,c)
 def test_two_forecast_values_in_same_parenthesis_not_promoted(self):
  t='（预期收入100亿元、客户200万）；其他内容。';c=self.case(t,'200万',end=t.index('；'))
  with self.assertRaisesRegex(ValueError,'Forecast'):self.kind(t,c)
class IndustryComparisonGuards(ScopedMetricGuards):
 def test_past_company_actual_compared_with_sector_forecast(self):
  t='Its growth rate of 59% in 2023 was double the forecast for the SASE sector.';c=self.case(t,'59%');self.assertEqual(self.kind(t,c),'REPORTED_DISCLOSURE')
 def test_company_forecast_does_not_become_actual(self):
  t='Its expected growth rate of 59% in 2027 was double the forecast for the SASE sector.';c=self.case(t,'59%')
  with self.assertRaisesRegex(ValueError,'Forecast'):self.kind(t,c)
 def test_own_forecast_not_comparator_exception(self):
  t='Its growth rate of 59% was double the forecast for its own company.';c=self.case(t,'59%')
  with self.assertRaisesRegex(ValueError,'Forecast'):self.kind(t,c)
 def test_future_main_growth_value_not_promoted(self):
  t='Its growth rate of 59% will be double the forecast for the SASE sector.';c=self.case(t,'59%')
  with self.assertRaisesRegex(ValueError,'Forecast'):self.kind(t,c)
class ProperOrganizationNameGuards(ScopedMetricGuards):
 def test_will_lab_proper_name_not_future(self):
  t='公司已获超7亿元融资，投资方含宽德智能学习实验室 (Will)。';c=self.case(t,'7亿元',end=t.index('。'));self.assertEqual(self.kind(t,c),'REPORTED_DISCLOSURE')
 def test_actual_will_future_still_rejected(self):
  t='Company will raise 7亿元 from an investor.';c=self.case(t,'7亿元')
  with self.assertRaisesRegex(ValueError,'Forecast'):self.kind(t,c)
 def test_forecast_even_with_lab_alias_still_rejected(self):
  t='宽德智能学习实验室 (Will) 预计融资7亿元。';c=self.case(t,'7亿元',end=t.index('。'))
  with self.assertRaisesRegex(ValueError,'Forecast'):self.kind(t,c)
 def test_lowercase_will_not_promoted_as_name(self):
  t='实验室(will)融资7亿元。';c=self.case(t,'7亿元',end=t.index('。'))
  with self.assertRaisesRegex(ValueError,'Forecast'):self.kind(t,c)
class TypedAttributionGuards(unittest.TestCase):
 def test_primary_source_policy_target_does_not_remain_objective(self):
  row={'quote':'IPv6活跃用户数达到8.5亿。','assertion_kind':'REPORTED_FACT','publisher':'Reporter'}
  self.assertEqual(reviewed_claim_kind(row,{'outcome':'FORECAST_SOURCE_CONFIRMED'},claim_kind),'FORECAST')
 def test_author_hypothesis_not_objective(self):
  row={'quote':'2031年营业收入400亿元。','assertion_kind':'REPORTED_FACT','publisher':'Author'}
  self.assertEqual(reviewed_claim_kind(row,{'outcome':'OPINION_ATTRIBUTED'},claim_kind),'AUTHOR_OPINION')
if __name__=='__main__':unittest.main()