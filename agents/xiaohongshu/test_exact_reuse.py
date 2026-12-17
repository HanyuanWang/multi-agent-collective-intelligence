import copy,unittest
import corpus_review as r
class ExactReuseTests(unittest.TestCase):
 def setUp(self):
  self.p={'notes':[{'note':{'note_id':'isolated-test','body':'完整正文，最后一段也不能丢失。'},'targets':[{'key':'funding:amount','value':'100万元'}],'existing_open_conflicts':[]}],'sources':[{'id':'b','content':'第二来源'},{'id':'a','content':'第一来源'}],'operator_scope_notes':[]}
 def test_only_source_order_is_ignored(self):
  q=copy.deepcopy(self.p);q['sources'].reverse()
  self.assertEqual(r.review_input_hash(q),r.review_input_hash(self.p))
 def test_body_field_source_and_scope_changes_all_invalidate(self):
  mutations=[lambda q:q['notes'][0]['note'].update(body='修订后的完整正文'),lambda q:q['notes'][0]['targets'][0].update(value='100万美元'),lambda q:q['sources'][0].update(content='来源纠正金额'),lambda q:q['operator_scope_notes'].append('单轮不能等同累计')]
  for mutate in mutations:
   q=copy.deepcopy(self.p);mutate(q)
   self.assertNotEqual(r.review_input_hash(q),r.review_input_hash(self.p))
 def test_company_and_existing_conflict_changes_invalidate(self):
  q=copy.deepcopy(self.p);q['notes'][0]['note']['note_id']='different-company-note'
  self.assertNotEqual(r.review_input_hash(q),r.review_input_hash(self.p))
  q=copy.deepcopy(self.p);q['notes'][0]['existing_open_conflicts']=[{'id':'conflict'}]
  self.assertNotEqual(r.review_input_hash(q),r.review_input_hash(self.p))
if __name__=='__main__':unittest.main()
