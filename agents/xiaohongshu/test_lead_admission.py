import unittest
from lead_admission import assess,source_check
class AdmissionTests(unittest.TestCase):
 def result(self,kind,subject,quote,fields=None,category='ai_venture_event'):
  return {'category':category,'claims':[{'kind':kind,'company_name':subject,'quote':quote,'fields':fields or {'status':'completed_claim'}}]}
 def test_viewpoint_never_admitted(self):
  quote='AI创业有七个方向，投资人看好。'
  self.assertEqual(assess(self.result('funding','AI',quote,category='ai_investment_view'),quote)[0],'excluded')
 def test_tutorial_never_admitted(self):
  quote='AI公司融资教程，教你注册公司。'
  self.assertEqual(assess(self.result('funding','公司',quote,category='tutorial'),quote)[0],'excluded')
 def test_product_is_not_target_event(self):
  quote='量子桥AI公司发布新模型产品。'
  self.assertEqual(assess(self.result('product','量子桥',quote),quote)[0],'excluded')
 def test_anonymous_founder_not_sufficient(self):
  quote='我离职创业，成立AI公司。'
  self.assertEqual(assess(self.result('team',None,quote),quote)[0],'excluded')
 def test_named_completed_funding_still_requires_verification(self):
  quote='量子桥AI公司完成天使轮融资。'
  state,_,items=assess(self.result('funding','量子桥',quote),quote)
  self.assertEqual(state,'pending_verification');self.assertEqual(len(items),1)
 def test_fundraising_not_completed(self):
  quote='量子桥AI公司正在融资。'
  self.assertEqual(assess(self.result('funding','量子桥',quote,{'status':'fundraising'}),quote)[0],'excluded')
 def source(self,text):return {'id':'test-only','url':'https://beta.fish.audio/blog/test','source_type':'company_statement','content':text}
 def candidate(self):return {'subject':'Fish Audio','kind':'funding','quote':'Fish Audio完成5200万美元种子轮融资','fields':{'round':'种子轮','amount_text':'5200万美元','currency':'美元','investors':['Coreline Ventures','未证实机构']}}
 def test_unsupported_investor_is_withheld(self):
  matched=source_check(self.candidate(),self.source('Fish Audio raised $52 million in seed funding, with Coreline Ventures participating.'))
  self.assertEqual(matched['approved_investors'],['Coreline Ventures']);self.assertEqual(matched['withheld_investors'],['未证实机构'])
 def test_wrong_round_does_not_verify(self):
  self.assertIsNone(source_check(self.candidate(),self.source('Fish Audio raised $52 million in Series A funding.')))
 def test_denial_does_not_verify(self):
  self.assertIsNone(source_check(self.candidate(),self.source('Fish Audio has not raised $52 million in seed funding.')))
 def test_wrong_currency_does_not_verify(self):
  row=self.candidate();row['fields']['currency']='人民币'
  self.assertIsNone(source_check(row,self.source('Fish Audio raised $52 million in seed funding.')))
 def test_investor_elsewhere_on_roundup_not_accepted(self):
  matched=source_check(self.candidate(),self.source('Fish Audio raised $52 million in seed funding.\nAnother company received investment from Coreline Ventures.'))
  self.assertEqual(matched['approved_investors'],[])
 def test_hypothetical_funding_not_candidate(self):
  quote='假设量子桥AI公司完成天使轮融资，应该如何分股？'
  self.assertEqual(assess(self.result('funding','量子桥',quote),quote)[0],'excluded')
 def test_screen_cannot_publish(self):
  quote='量子桥AI公司完成天使轮融资。'
  row=self.result('funding','量子桥',quote);row['review_stage']='screen'
  self.assertEqual(assess(row,quote)[0],'pending_extraction')

 def test_founding_disclosure_does_not_verify_funding(self):
  row=self.candidate();row['fields']={'investors':[]}
  self.assertIsNone(source_check(row,self.source('Fish Audio成立了一家AI公司。')))

 def test_a_round_does_not_match_pre_a_substring(self):
  row=self.candidate();row['fields']['round']='A轮'
  self.assertIsNone(source_check(row,self.source('Fish Audio raised $52 million in Pre-A轮融资.')))
 def test_a_plus_does_not_match_a_round(self):
  row=self.candidate();row['fields']['round']='A+轮'
  self.assertIsNone(source_check(row,self.source('Fish Audio raised $52 million in A轮融资.')))
