import unittest
from wi_industry_research import QUANTITY,analyze_research,literal_year_mentions
class ChineseCompositeMoneyLiterals(unittest.TestCase):
 def values(self,text):return [m.group().strip() for m in QUANTITY.finditer(text)]
 def test_trillion_dollars_not_two_measurements(self):self.assertEqual(self.values('估值约1万4000亿美元。'),['1万4000亿美元'])
 def test_twelve_thousand_billions_not_year2000(self):
  self.assertEqual(self.values('此前估值1万2000亿美元。'),['1万2000亿美元']);self.assertEqual(literal_year_mentions('此前估值1万2000亿美元。'),[])
 def test_rmb_composite(self):self.assertEqual(self.values('市场规模2万3500亿元。'),['2万3500亿元'])
 def test_spaced_composite(self):self.assertEqual(self.values('估值1 万 4000 亿美元。'),['1 万 4000 亿美元'])
 def test_two_real_distinct_amounts_retained(self):self.assertEqual(self.values('1万4000亿美元估值，筹资300亿美元。'),['1万4000亿美元','300亿美元'])
 def test_standard_decimal_trillion_unchanged(self):self.assertEqual(self.values('估值1.4万亿美元。'),['1.4万亿美元'])
 def test_non_money_ten_thousand_counts_unchanged(self):self.assertEqual(self.values('3万用户与2000万美元。'),['3万','2000万美元'])
 def test_downstream_only_one_quantity(self):
  d={'title':'AI投融资研究','url':'https://example.com/research','paragraphs':[{'id':'p1','text':'人工智能企业拟融资，估值约1万4000亿美元。'}]};a=analyze_research(d);q=a.get('quantitative_data',[])
  if not q:q=[x for x in a.get('observations',[]) if x.get('field')=='quantitative_data']
  self.assertEqual([x.get('raw_value',x.get('data',{}).get('raw_value')) for x in q],['1万4000亿美元'])
if __name__=='__main__':unittest.main()
