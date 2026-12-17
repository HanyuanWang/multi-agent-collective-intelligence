import unittest
from wi_industry_research import QUANTITY
class SignedQuantityRegression(unittest.TestCase):
 def values(self,text):return [(m.group().strip(),m.group('unit')) for m in QUANTITY.finditer(text)]
 def test_date_tail_not_an_interval(self):self.assertEqual(self.values('联想10/29 -6.9%'),[('-6.9%','%')])
 def test_negative_financial_amount(self):self.assertEqual(self.values('自由现金流-424亿，亏损−0.07亿元。'),[('-424亿','亿'),('−0.07亿元','亿元')])
 def test_currency_sign_orders(self):self.assertEqual(self.values('USD -1.2 million与-$3 million'),[('USD -1.2 million','million'),('-$3 million','million')])
 def test_positive_sign_preserved(self):self.assertEqual(self.values('同比+23%'),[('+23%','%')])
 def test_actual_ranges_unchanged(self):self.assertEqual(self.values('定价10–20美元，增长10-20%'),[('10–20美元','美元'),('10-20%','%')])
 def test_model_and_exponents_not_measurements(self):self.assertEqual(self.values('INT4 BF16 GPT4 GB 1e-3% v1.5ms 2026-10-29'),[])
 def test_unsigned_and_units(self):self.assertEqual(self.values('$1.505 billion和28.16%'),[('$1.505 billion','billion'),('28.16%','%')])
if __name__=='__main__':unittest.main()
