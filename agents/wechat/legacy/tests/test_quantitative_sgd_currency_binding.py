"""Number-local Singapore dollar binding; no network and no production data."""
import sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from wi_research_quality import currency_for_value as currency,quantity_fields
class SGDCurrencyBindingTests(unittest.TestCase):
 def test_real_zaobao_USD300b_equivalent_SGD383b_do_not_share_currency(self):
  text='AI投资规模达300亿美元（约383亿新元），公司随后披露年度经营进展。'
  self.assertEqual(currency(text,'300亿美元'),'USD');self.assertEqual(currency(text,'383亿'),'SGD');self.assertEqual(currency(text,'383亿新元'),'SGD')
  q=quantity_fields({'data':{'raw_value':'383亿','unit':'亿'},'quote':text,'publisher':'Synthetic isolated Zaobao wording fixture'})
  self.assertEqual(q['currency'],'SGD');self.assertEqual(q['value'],'383亿')
 def test_explicit_SGD_prefix_suffix_and_S_symbol_not_US_symbol(self):
  for text,raw in [('募集SGD38300000000','38300000000'),('募集383亿新加坡元','383亿'),('融资新元约383亿','383亿'),('融资S$383亿','383亿')]:
   with self.subTest(text=text):self.assertEqual(currency(text,raw),'SGD')
  self.assertEqual(currency('融资US$100','100'),'USD');self.assertIsNone(currency('融资$100','100'));self.assertIsNone(currency('融资100元','100元'))
 def test_SGD_does_not_turn_percent_multiplier_or_explicit_exchange_rate_into_money(self):
  text='SGD项目支出同比增长3%，效率提升12倍，美元兑新元汇率为1.28新元。'
  self.assertIsNone(currency(text,'3%'));self.assertIsNone(currency(text,'12倍'));self.assertIsNone(currency(text,'1.28'))
  self.assertIsNone(currency('exchange rate is SGD1.28','1.28'))
  self.assertIsNone(currency('汇率为SGD1.28','SGD1.28'));self.assertIsNone(currency('错误表达SGD3%','SGD3%'))
if __name__=='__main__':unittest.main()
