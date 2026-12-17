import pg_store
import json,unittest
from unittest.mock import patch
from lead_admission import source_check,supplement_fields
class FieldReviewGateTests(unittest.TestCase):
 def alias_case(self):
  row={'subject':'测试公司','kind':'funding','quote':'测试公司完成种子轮融资','fields':{'round':'种子轮','investors':[]}}
  source={'id':'fixture','url':'https://fixture.example/funding','source_type':'company_statement','content':'Test Alias announced seed funding.'}
  registry={'测试公司':[{'url':source['url'],'subject_aliases':[{'name':'Test Alias','evidence_source_id':'identity-fixture'}]}]}
  return row,source,registry
 def test_official_alias_requires_locatable_identity_evidence(self):
  row,source,registry=self.alias_case();source['identity_sources']={'identity-fixture':{'content':'Test Alias (测试公司)'}}
  with patch('pathlib.Path.read_text',return_value=json.dumps(registry)):self.assertIsNotNone(source_check(row,source))
 def test_alias_name_alone_is_not_identity(self):
  row,source,registry=self.alias_case()
  with patch('pathlib.Path.read_text',return_value=json.dumps(registry)):self.assertIsNone(source_check(row,source))
 def test_other_company_identity_cannot_authorize_alias(self):
  row,source,registry=self.alias_case();source['identity_sources']={'identity-fixture':{'content':'Test Alias (另一公司)'}}
  with patch('pathlib.Path.read_text',return_value=json.dumps(registry)):self.assertIsNone(source_check(row,source))
 def conditional(self,text):
  row={'subject':'Fish Audio','kind':'funding','quote':'Fish Audio完成种子轮融资','fields':{'round':'种子轮','investors':[]}}
  source={'id':'fixture','url':'https://fish.audio/funding','source_type':'company_statement','content':text}
  return source_check(row,source)
 def test_conditions_precedent_do_not_establish_completion(self):
  self.assertIsNone(self.conditional('Fish Audio announced seed funding subject to satisfaction of the conditions precedent.'))
 def test_pending_settlement_does_not_establish_completion(self):
  self.assertIsNone(self.conditional('Fish Audio完成种子轮融资的协议已签署，尚待交割。'))
 def reviewed(self,field,value,quote='公司完成超亿元人民币B轮融资',sid='primary'):
  return {'field':field,'observed_value':value,'quote':quote,'outcome':'corroborated','source_id':sid}
 def test_missing_amount_supplemented_only_from_primary_quote(self):
  quote='公司完成超亿元人民币B轮融资';fields,audit=supplement_fields({},[self.reviewed('amount_text','超亿元人民币')],{'id':'primary','content':quote})
  self.assertEqual(fields['amount_text'],'超亿元人民币');self.assertEqual(audit['amount_text']['source_id'],'primary')
 def test_existing_claim_not_silently_overwritten(self):
  fields,audit=supplement_fields({'amount_text':'500万元'},[self.reviewed('amount_text','超亿元人民币')],{'id':'primary','content':'公司完成超亿元人民币B轮融资'})
  self.assertEqual(fields['amount_text'],'500万元');self.assertEqual(audit,{})
 def test_unrelated_source_cannot_supply_field(self):
  fields,_=supplement_fields({},[self.reviewed('amount_text','超亿元人民币',sid='other')],{'id':'primary','content':'公司完成超亿元人民币B轮融资'})
  self.assertNotIn('amount_text',fields)
 def test_valuation_is_not_financing_amount(self):
  quote='公司完成融资，投后估值数亿元。';fields,_=supplement_fields({},[self.reviewed('amount_text','数亿元',quote)],{'id':'primary','content':quote})
  self.assertNotIn('amount_text',fields)

 def date_case(self,core=False):
  quote='Fish Audio raised $52 million in seed funding.'
  row={'subject':'Fish Audio','kind':'funding','quote':'Fish Audio完成种子轮融资','fields':{'round':'种子轮','investors':[],'event_date_text':'8月完成'},'_field_reviews':[{'field':'event_date_text','outcome':'not_confirmed','observed_value':None,'quote':quote,'source_id':'primary'}]}
  if core:row['_field_reviews'].append({'field':'event_core','outcome':'corroborated','observed_value':'reviewed','quote':quote,'source_id':'primary'})
  return row,{'id':'primary','url':'https://fish.audio/funding','source_type':'company_statement','content':quote}
 def test_unconfirmed_date_still_blocks_without_explicit_core_review(self):
  self.assertIsNone(source_check(*self.date_case()))
 def test_explicit_core_review_isolates_date_instead_of_confirming_it(self):
  result=source_check(*self.date_case(core=True))
  self.assertEqual(result['withheld_fields']['event_date_text']['status'],'not_confirmed')
  self.assertEqual(result['withheld_fields']['event_date_text']['claimed_value'],'8月完成')
