import unittest
from .rules import valid_name,mentioned,terms_for,screen
from .service import source_verdict

class SafetyTests(unittest.TestCase):
 def test_names(self):
  for v in ['近日','公司','某公司完成亿元融资','这是一句新闻。']:self.assertFalse(valid_name(v))
  self.assertTrue(valid_name('FurtherAI'))
 def test_short_abbreviation(self):
  self.assertFalse(mentioned('AI','FurtherAI'))
  self.assertFalse(mentioned('RSI','Reversible'))
 def test_theme_expansion(self):self.assertIn('自进化',terms_for('RSI'))
 def test_media_never_primary(self):
  src={'s':{'content':'a real source quote','url':'https://example.test','source_type':'media','collected_at':'2026-01-01'}}
  z={'verdict':'REPORT_SUPPORTED','evidence':[{'source_id':'s','quote':'a real source quote','char_start':0,'char_end':19}]}
  self.assertEqual(source_verdict(z,src)[0],'REPORT_SUPPORTED')
 def test_fake_quote(self):
  z={'verdict':'SUPPORTED','evidence_level':'PRIMARY_SOURCE_SUPPORTED','primary_source_ids':['s'],'evidence':[{'source_id':'s','quote':'false quote','char_start':0,'char_end':11}]}
  src={'s':{'content':'another text','url':'https://example.test','source_type':'company_statement','collected_at':'2026-01-01'}}
  self.assertEqual(source_verdict(z,src)[0],'UNVERIFIED')
 def test_no_evidence_no_recommendation(self):self.assertEqual(screen([],['机器人'])['category'],'C')
 def test_identity_alone_watch(self):
  x=[{'evidence_id':'a','verdict':'VERIFIED','field_name':'subject'}]
  self.assertEqual(screen(x,['机器人'])['category'],'B')
 def test_conflict_blocks_priority(self):
  x=[{'evidence_id':str(i),'verdict':v,'field_name':f} for i,(f,v) in enumerate([('subject','VERIFIED'),('product','VERIFIED'),('amount','CONFLICTED')])]
  self.assertEqual(screen(x,['机器人'])['category'],'C')
 def test_media_product_does_not_promote(self):
  x=[{'evidence_id':'a','verdict':'VERIFIED','field_name':'subject'},{'evidence_id':'b','verdict':'REPORT_SUPPORTED','field_name':'product'}]
  self.assertEqual(screen(x,['机器人'])['category'],'B')
 def test_unrelated_theme_cannot_priority(self):
  x=[{'evidence_id':'a','verdict':'VERIFIED','field_name':'subject'},{'evidence_id':'b','verdict':'VERIFIED','field_name':'product'}]
  self.assertEqual(screen(x,['算力'],False)['category'],'B')
  self.assertEqual(screen(x,['机器人'],True)['category'],'A')

if __name__=='__main__':unittest.main()
