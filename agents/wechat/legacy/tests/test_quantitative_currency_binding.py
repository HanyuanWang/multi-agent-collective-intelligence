import sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from wi_research_quality import currency_for_value as currency,quantity_fields
class CurrencyBindingTests(unittest.TestCase):
 def test_real_quantity_field_derivation_uses_number_local_currency(self):
  q=quantity_fields({'data':{'raw_value':'11亿元','unit':'亿元'},'quote':'B轮11亿元人民币，B+轮3亿美元。','publisher':'原公司'})
  self.assertEqual(q['currency'],'CNY');self.assertEqual(q['fields']['currency_binding_rule'],'number-local-explicit-currency-1.0')
 def test_mixed_currency_values_never_borrow_other_amount_unit(self):
  q='银河通用B轮11亿元人民币，B+轮3亿美元，累计超32亿元。'
  self.assertEqual(currency(q,'11亿元'),'CNY')
  self.assertEqual(currency(q,'3亿美元'),'USD')
  self.assertIsNone(currency(q,'32亿元'))
 def test_chinese_robot_threshold_is_not_usd_from_neighbor(self):
  q='国内估值超过200亿元人民币的超过10家，硅谷超过20亿美元的可能5家。'
  self.assertEqual(currency(q,'200亿元'),'CNY')
  self.assertEqual(currency(q,'20亿美元'),'USD')
 def test_percentage_and_multiplier_do_not_inherit_currency(self):
  q='融资15.8亿美元同比下降24.5%，国外7.2亿美元是国内的12倍。'
  self.assertIsNone(currency(q,'24.5%'));self.assertIsNone(currency(q,'12倍'))
 def test_prefix_and_suffix_explicit_currencies(self):
  for q,v,want in [('获得5000万英镑融资','5000万','GBP'),('募得人民币约3亿元','3亿元','CNY'),('融资CHF 150000','150000','CHF'),('报价HK$100','100','HKD'),('投入10万日元','10万','JPY'),('售价€20','20','EUR')]:
   with self.subTest(q=q):self.assertEqual(currency(q,v),want)
 def test_bare_currency_symbols_and_unspecified_yuan_are_ambiguous(self):
  for q,v in [('价格$20','20'),('成本¥100','100'),('报价100元','100元')]:
   self.assertIsNone(currency(q,v))
 def test_same_literal_in_two_different_currencies_is_unresolved(self):
  self.assertIsNone(currency('投入1亿元人民币，另有1亿美元融资。','1亿'))
 def test_explicit_value_retained_despite_other_context_currencies(self):
  self.assertEqual(currency('成本美元报价，融资5000万英镑。','5000万英镑'),'GBP')

if __name__=='__main__':unittest.main()
