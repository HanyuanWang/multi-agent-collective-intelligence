"""Scope qualifiers must survive get_evidence and compact without leaking raw receipts."""
import json,unittest
import wi_db as db
import wi_reference_field_review as fields
import wi_reference_retrieval as retrieval
from tests import test_reference_field_review as field_tests

class ScopeProjectionTests(unittest.TestCase):
 def test_safe_scope_strings_truncated_and_paths_omitted(self):
  value={'value':1,'basis':'b'*500,'research_object':'r'*500,'period':'2026H1','model':'MTP-excluded',
         'is_estimate':False,'raw_path':'PRIVATE','scope':{'raw_path':'PRIVATE','basis':'not audited'}}
  for project in (fields._public_value,retrieval._public_review_value):
   result=project(value)
   self.assertEqual(len(result['basis']),400);self.assertEqual(len(result['research_object']),400)
   self.assertEqual(result['period'],'2026H1');self.assertEqual(result['model'],'MTP-excluded')
   self.assertFalse(result['is_estimate']);self.assertNotIn('PRIVATE',json.dumps(result))

class ScopeProjectionPGTests(unittest.TestCase):
 setUpClass=classmethod(field_tests.FieldReviewPGTests.setUpClass.__func__)
 tearDownClass=classmethod(field_tests.FieldReviewPGTests.tearDownClass.__func__)
 fixture=field_tests.FieldReviewPGTests.fixture
 write=field_tests.FieldReviewPGTests.write
 def test_claim_and_ref_get_evidence_preserve_basis_without_composite_upgrade(self):
  assert db.SCHEMA.startswith('wi_test_')
  for ref in (False,True):
   with self.subTest(ref=ref):
    article,observation,rid,packet=self.fixture(ref=ref)
    value={'value':100,'unit':'亿元人民币','period':'2025','basis':'合并财务报表口径；仅核对来源披露，未独立财务审计',
           'research_object':'Synthetic company','is_estimate':False,'raw_path':'PRIVATE'}
    review=packet['reviews'][0];review['reviewed_value']=value
    fields.import_packet(self.write(packet))
    result=retrieval.get_evidence(review['evidence_id'])
    returned=result['field_reviews'][0]['reviewed_value']
    self.assertEqual(returned['basis'],value['basis'])
    self.assertEqual(returned['research_object'],value['research_object'])
    self.assertFalse(returned['is_estimate'])
    self.assertEqual(result['verification_status'],'UNVERIFIED')
    self.assertFalse(result['field_reviews_verify_composite'])
    compact=retrieval._compact_evidence(result)
    self.assertEqual(compact['field_reviews'][0]['reviewed_value'],returned)
    self.assertEqual(compact['field_review_count'],1)
    self.assertNotIn('PRIVATE',json.dumps(result));self.assertNotIn('PRIVATE',json.dumps(compact))
 def test_compact_three_field_limit_explicit(self):
  article,observation,rid,packet=self.fixture(ref=True)
  fields.import_packet(self.write(packet))
  result=retrieval.get_evidence(packet['reviews'][0]['evidence_id'])
  result['field_reviews']=result['field_reviews']*4
  compact=retrieval._compact_evidence(result)
  self.assertEqual(len(compact['field_reviews']),3)
  self.assertEqual(compact['field_review_count'],4)
  self.assertTrue(compact['field_reviews_truncated'])

if __name__=='__main__':unittest.main()
