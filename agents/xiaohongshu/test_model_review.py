import unittest
from model_review import validate
from publication import parse_value
from relevance_rules import discovery_priority
class ReviewTests(unittest.TestCase):
 def item(self,body):return [{'note_id':'isolated-test','body':body,'title':'test'}]
 def result(self,quote,fields=None):return {'notes':[{'note_id':'isolated-test','category':'ai_venture_event','value_score':80,'reason':'test','evidence_quotes':[quote],'companies':[],'claims':[{'kind':'funding','company_name':'甲公司','quote':quote,'fields':fields or {}}]}]}
 def test_fabricated_value_dropped(self):
  quote='甲公司正在融资，寻求投资机构支持。';r=validate(self.result(quote,{'status':'completed_claim','amount_text':'1000万元','investors':['虚构投资方']}),self.item(quote))[0]
  self.assertIsNone(r['claims'][0]['fields']['amount_text']);self.assertEqual(r['claims'][0]['fields']['investors'],[]);self.assertEqual(r['claims'][0]['fields']['status'],'fundraising')
 def test_title_cannot_supply_proof(self):
  r=self.result('标题里的融资');r['notes'][0]['claims']=[]
  out=validate(r,self.item('正文只在讲入门教程。'))[0];self.assertEqual(out['category'],'uncertain')
 def test_id_mismatch_rejected(self):
  r=self.result('真实引句');r['notes'][0]['note_id']='wrong'
  with self.assertRaises(ValueError):validate(r,self.item('真实引句'))
 def test_priority_is_not_relevance_fact(self):
  self.assertGreater(discovery_priority('AI创始人离职创业获得首批客户'),discovery_priority('大模型零基础入门教程'))
 def test_public_date_requires_year(self):self.assertEqual(parse_value('10-14 广东'),(None,None))
if __name__=='__main__':unittest.main()
