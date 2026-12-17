import unittest
from wi_research_quality import claim_kind

ACTUAL='IsoDDE在和训练集低相似度的测试样本上，成功率是AlphaFold3的两倍以上；在抗体-抗原高精度预测上，是AlphaFold3的2.3倍、Boltz-2的19.8倍。'

class AntibodyPredictionKindTests(unittest.TestCase):
 def row(self,text):return {'quote':text,'assertion_kind':'FORECAST','publisher':'Original study'}
 def test_measured_prediction_task_is_not_a_market_forecast(self):
  self.assertEqual(claim_kind(self.row(ACTUAL)),'REPORTED_DISCLOSURE')
 def test_actual_future_markers_are_never_removed(self):
  for marker in ('预计','有望','我们forecast','We expect '):
   with self.subTest(marker=marker):self.assertEqual(claim_kind(self.row(marker+ACTUAL)),'FORECAST')
 def test_market_projection_with_task_words_stays_forecast(self):
  self.assertEqual(claim_kind(self.row(ACTUAL+'预测市场规模2027年将翻倍。')),'FORECAST')
 def test_prediction_to_a_future_year_stays_forecast(self):
  self.assertEqual(claim_kind(self.row(ACTUAL+'预测到2027年达到50%。')),'FORECAST')
 def test_unqualified_chinese_prediction_not_exempt(self):
  self.assertEqual(claim_kind(self.row('抗体预测收入达到20亿元。')),'FORECAST')
 def test_author_opinion_stays_opinion(self):
  self.assertEqual(claim_kind(self.row('我们认为，'+ACTUAL)),'AUTHOR_OPINION')

if __name__=='__main__':unittest.main()
