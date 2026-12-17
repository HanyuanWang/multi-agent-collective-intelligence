import unittest
from wechat_investment_evidence import classify,sector_from_profile,assess
class EvidenceTests(unittest.TestCase):
 def test_history_is_not_new_financing(self):
  text='我们曾投资了测试机器人公司。该公司今年招聘算法工程师。'
  r=classify('历史项目介绍',text)
  self.assertEqual(r['category'],'B');self.assertNotIn('A',r['labels'])
 def test_title_is_not_body_evidence(self):
  self.assertEqual(classify('测试公司获得亿元融资','本周邀请大家参加机构年会。')['category'],'D')
 def test_multiple_subjects_have_exact_spans(self):
  text='测试甲完成A轮融资。测试乙完成天使轮融资。'
  r=classify('项目融资',text)
  self.assertEqual([x['company_name'] for x in r['reasons']],['测试甲','测试乙'])
  for x in r['reasons']:self.assertEqual(text[x['start']:x['end']],x['quote'])
 def test_plan_is_not_disclosure(self):
  self.assertNotEqual(classify('融资计划','测试公司计划完成A轮融资。')['category'],'A')
 def test_partial_official_is_e4(self):
  e={'integrity_status':'PARTIAL_CONTENT','field_name':'funding_event','quote':'测试公司完成A轮融资。','title':'融资','publisher':'机构'}
  self.assertEqual(assess(e,True)['grade'],'E4')
 def test_conflicting_sectors_stay_pending(self):
  x={'profile':{'structured_field_evidence':{'ai_track':[{'value':v,'article_id':'test','quote':'测试引用'} for v in ['大模型','机器人']]}}}
  self.assertIsNone(sector_from_profile(x)[0])
 def test_no_evidence_no_sector(self):
  self.assertIsNone(sector_from_profile({'ai_track':'大模型'})[0])
if __name__=='__main__':unittest.main()
