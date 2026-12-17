from pathlib import Path
import copy,json,sys,unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_quantitative_confirmation_quality as h
B=h.OUT
PLAN=next(B.glob('preview-plan-*.json'))
plan=json.loads(PLAN.read_text('utf8'));snapshot=json.loads(Path(plan['complete_preimage']['path']).read_text('utf8'));review=json.loads(Path(plan['review_path']).read_text('utf8'))
class ExistingConfirmationDowngradeTests(unittest.TestCase):
 def test_actual_source_bound_frozen_preview(self):
  proof=h.validate_snapshot(copy.deepcopy(snapshot),copy.deepcopy(review),plan['review_sha256'],plan['review_sha256']);self.assertEqual(proof['new_claim_and_quantity_status'],'UNVERIFIED');self.assertTrue(proof['original_values_changed']is False)
 def test_wrong_plan_SHA_refused_before_DB(self):
  with patch.object(h.db,'connection',side_effect=AssertionError('No DB read allowed')):
   with self.assertRaisesRegex(ValueError,'SHA required'):h.apply(PLAN,'0'*64)
 def test_reuses_exact_outer_transaction_and_restores_binding_on_failure(self):
  conn=object();before=h.db.connection
  with self.assertRaisesRegex(RuntimeError,'simulated local failure'):
   with h._same_transaction(conn):
    with h.db.connection()as current:self.assertIs(current,conn)
    raise RuntimeError('simulated local failure')
  self.assertIs(h.db.connection,before)
 def test_multithreaded_apply_binding_refused(self):
  before=h.db.connection
  with patch.object(h.threading,'active_count',return_value=2):
   with self.assertRaisesRegex(ValueError,'single-thread'):
    with h._same_transaction(object()):pass
  self.assertIs(h.db.connection,before)

def negative(name):
 def run(self):
  s=copy.deepcopy(snapshot);r=copy.deepcopy(review);actualsha=expectedsha=plan['review_sha256']
  if name=='review_file_hash':actualsha='0'*64
  elif name=='wrong_cohort':r['run_id']='another-run'
  elif name=='wrong_fixed_ID':r['research_id']='aa739ef08bd17ee0711b0136522b12a1'
  elif name=='wrong_decision':r['decision']='PRIMARY_DISCLOSURE_CONFIRMED'
  elif name=='claim_not_P':s['claim']['verification_status']='UNVERIFIED'
  elif name=='quantity_not_P':s['quantity']['verification_status']='CONFLICT'
  elif name=='frozen_item_not_P':s['qv_item']['reviewed_outcome']='UNRESOLVED_NEEDS_PRIMARY'
  elif name=='later_case':s['latest_case']['id']='newer-case'
  elif name=='case_hash_changed':s['latest_case']['conclusion']+='changed'
  elif name=='newer_local_review':s['previous_latest_local_review']={'review_id':'later','decision':'NON_FACTUAL_MEASUREMENT'}
  elif name=='source_changed':r['source_url']='https://different.example/article'
  elif name=='full_parent':s['parent_research_document']['body_complete']=True
  elif name=='metadata_only_parent':s['parent_research_document']['metadata_only']=True
  elif name=='scope_not_truncated':s['parent_research_document']['provenance']['quality_scope_review']['full_original_not_obtained']=False
  elif name=='changed_original_parent_version':s['parent_research_document']['source_version']=1
  elif name=='current_article_is_full':s['current_article']['analysis_allowed']=True
  elif name=='wrong_original_quote':r['original_evidence']+='tail'
  elif name=='wrong_full_paragraph':r['full_context']+='tail'
  elif name=='wrong_original_value':r['original_value']='700万美元'
  elif name=='wrong_source_raw_SHA':r['raw_body_sha256']='0'*64
  elif name=='wrong_title_DOM':r['DOM_title']='a different unrelated title'
  elif name=='wrong_separate_body_ID':r['separate_body_research_id']='unrelated'
  else:raise AssertionError(name)
  with self.assertRaises((ValueError,KeyError)):h.validate_snapshot(s,r,actualsha,expectedsha)
 return run
for name in ['review_file_hash','wrong_cohort','wrong_fixed_ID','wrong_decision','claim_not_P','quantity_not_P','frozen_item_not_P','later_case','case_hash_changed','newer_local_review','source_changed','full_parent','metadata_only_parent','scope_not_truncated','changed_original_parent_version','current_article_is_full','wrong_original_quote','wrong_full_paragraph','wrong_original_value','wrong_source_raw_SHA','wrong_title_DOM','wrong_separate_body_ID']:setattr(ExistingConfirmationDowngradeTests,'test_refuse_'+name,negative(name))
if __name__=='__main__':unittest.main()
