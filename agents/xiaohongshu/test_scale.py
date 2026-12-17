import unittest
from entity_gate import name_gate
from adapters import adapter_for,ProviderUnavailable
from relevance_rules import discovery_priority
class ScaleTests(unittest.TestCase):
 def test_name_sentence_gate(self):
  self.assertIsNotNone(name_gate('公司已在两个月内'));self.assertIsNotNone(name_gate('团队已'));self.assertIsNone(name_gate('OpusClip'));self.assertIsNone(name_gate('探索无尽'))
 def test_disabled_provider_is_independent(self):
  with self.assertRaises(ProviderUnavailable):adapter_for({'cursor':{'provider':'qovia'}}).execute({})
  self.assertEqual(adapter_for({'cursor':{}}).name,'browser')
 def test_query_event_priority_keeps_tutorial_low(self):self.assertGreater(discovery_priority('机器人创业团队获得首批客户'),discovery_priority('机器人入门教程'))

 def test_investor_string_is_not_character_list(self):
  from model_review import validate
  q='甲公司完成融资，投资方为机构甲。'
  data={'notes':[{'note_id':'isolated','category':'ai_venture_event','value_score':80,'evidence_quotes':[q],'companies':[],'claims':[{'kind':'funding','company_name':'甲公司','quote':q,'fields':{'investors':'机构甲','status':'completed_claim'}}]}]}
  r=validate(data,[{'note_id':'isolated','body':q,'title':'测试'}]);self.assertEqual(r[0]['claims'][0]['fields']['investors'],[])
if __name__=='__main__':unittest.main()
