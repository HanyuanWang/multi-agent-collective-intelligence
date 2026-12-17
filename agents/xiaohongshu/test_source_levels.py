import unittest
import corpus_review as r
class SourceLevels(unittest.TestCase):
 def test_secondary_media_is_not_a_verified_fact(self):
  z={'verdict':'SUPPORTED','reason':'报道列出融资金额','evidence':[{'source_id':'s'}]}
  r.classify_support(z,{'s':{'url':'https://www.36kr.com/p/example','source_type':'corpus_public_html'}})
  self.assertEqual(z['verdict'],'REPORT_SUPPORTED')
 def test_original_investor_disclosure_retains_its_limited_scope(self):
  z={'verdict':'SUPPORTED','reason':'公告直接披露本轮金额','evidence':[{'source_id':'s'}]}
  r.classify_support(z,{'s':{'url':'https://example.com/announcement','source_type':'investor_statement'}})
  self.assertEqual(z['verdict'],'SUPPORTED');self.assertIn('不等于到账',z['verification_scope'])
 def test_performance_claim_without_measurement_stays_unverified(self):
  z={'verdict':'SUPPORTED','reason':'支持报道存在，但缺少基准产品及成本测算数据','evidence':[{'source_id':'s'}]}
  r.classify_support(z,{'s':{'url':'https://example.com/announcement','source_type':'company_statement'}})
  self.assertEqual(z['verdict'],'REPORT_SUPPORTED')
 def test_existing_conflicts_are_never_promoted(self):
  z={'verdict':'CONFLICTED','reason':'金额冲突','evidence':[]};r.classify_support(z,{})
  self.assertEqual(z['verdict'],'CONFLICTED')
 def test_cache_identity_follows_executing_rules(self):
  from unittest.mock import patch
  before=r.validation_policy_hash();self.assertEqual(before,r.validation_policy_hash())
  with patch.object(r,'classify_support',lambda z,s:None):self.assertNotEqual(before,r.validation_policy_hash())
 def test_investor_enthusiasm_is_not_an_objective_fact(self):
  z={'verdict':'SUPPORTED','reason':'公告如此描述','evidence':[{'source_id':'s'}]}
  r.classify_support(z,{'s':{'url':'https://example.com','source_type':'investor_statement'}},{'value':'本轮超募充分反映投资人高度认可'})
  self.assertEqual(z['verdict'],'REPORT_SUPPORTED')
if __name__=='__main__':unittest.main()
