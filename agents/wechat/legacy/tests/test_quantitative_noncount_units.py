import sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from wi_research_quality import metric_type_for_value as metric
class NoncountUnitTests(unittest.TestCase):
 def test_money_in_user_context_is_never_a_user_count(self):
  for quote,value in [('一名用户完成注册阶段的AI交流，成本约为1元。','1元'),('每位开发者每个活跃日13美元，每月150到250美元。','13美元'),('用户每个月支付20美元订阅费。','20美元'),('某客户每月支付USD 50。','USD 50')]:
   with self.subTest(value=value):self.assertNotEqual(metric(quote,value),'customer_count')
 def test_percent_is_not_an_absolute_customer_count(self):
  self.assertNotEqual(metric('90%用户每日成本低于30美元。','90%'),'customer_count')
 def test_real_count_without_currency_is_retained(self):
  self.assertEqual(metric('平台注册用户超过9000人。','9000'),'customer_count');self.assertEqual(metric('公司拥有1亿用户。','1亿'),'customer_count')
 def test_one_sentence_money_and_user_count_stay_separate(self):
  q='公司融资500万美元，现有用户20万。';self.assertEqual(metric(q,'500万美元'),'financing');self.assertEqual(metric(q,'20万'),'customer_count')
 def test_existing_finance_and_real_technical_metrics_retained(self):
  self.assertEqual(metric('公司估值20亿美元。','20亿美元'),'valuation');self.assertEqual(metric('模型准确率达到90%。','90%'),'model_performance')
if __name__=='__main__':unittest.main()
