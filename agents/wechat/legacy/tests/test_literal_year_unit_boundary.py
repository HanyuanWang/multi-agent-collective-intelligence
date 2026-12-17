import sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from wi_industry_research import literal_year_mentions as years
class LiteralYearUnitBoundaryTests(unittest.TestCase):
 def test_real_funding_quote_is_not_the_year_2000(self):
  self.assertEqual(years('近日，途乐美寓完成2000万元人民币天使轮融资。'),[])
 def test_actual_year_is_retained_alongside_money(self):
  self.assertEqual(years('2025年4月，企业完成2000万元融资。'),[2025])
 def test_iso_dates_and_year_comparisons_remain(self):
  self.assertEqual(years('2026-04-08披露，相较2024年增长。'),[2026,2024])
 def test_forecast_year_and_range_remain_literal_mentions(self):
  self.assertEqual(years('预计到2030年增长，2025至2029年预测。'),[2030,2025,2029])
 def test_currency_prefix_and_metrics_are_not_years(self):
  for s in ['USD 2000','售价$2025','完成2025次测试','用户2000人','性能2000 TOPS','处理2025 tokens']:
   with self.subTest(s=s):self.assertEqual(years(s),[])
 def test_same_year_is_deduplicated_without_normalizing_period(self):
  self.assertEqual(years('2025年发布2025/04/08报告，数据为2024年。'),[2025,2024])
if __name__=='__main__':unittest.main()
