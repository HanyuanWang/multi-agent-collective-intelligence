import unittest
from decimal import Decimal
import pg_store as s
class GapReviewSafety(unittest.TestCase):
 def test_positive_profit_does_not_mean_positive_adjusted_profit(self):
  with s.db() as c:
   rows=c.execute("SELECT metric,value FROM research_facts WHERE period='2026Q1' AND unit='CNY'").fetchall()
   values={r['metric']:Decimal(r['value']) for r in rows}
   self.assertGreater(values['归属于上市公司股东净利润'],0)
   self.assertLess(values['扣除非经常性损益后归属于上市公司股东净利润'],0)
 def test_near_fifteen_percent_keeps_qualifier(self):
  with s.db() as c:
   row=c.execute("SELECT * FROM research_facts WHERE metric='清科公开统计TOP5融资金额占比近似值'").fetchone()
   self.assertEqual(row['unit'],'%_near');self.assertIn('接近',row['scope'])
