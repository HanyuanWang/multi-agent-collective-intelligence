"""INVALID-chain quarantine in disposable PG only. No production apply, HTTP or facts."""
import copy,json,unittest,uuid
from pathlib import Path
from tests import test_quantitative_fragment_quality as base
from tests.test_quantitative_fragment_quality import db,cq,qv,ROOT,fragment
import wi_quantitative_review_quality as reviewed
class InvalidDerivationPGTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):base.GeneratedFragmentPGTests.setUpClass.__func__(cls)
 @classmethod
 def tearDownClass(cls):base.GeneratedFragmentPGTests.tearDownClass.__func__(cls)
 def setUp(self):base.GeneratedFragmentPGTests.setUp(self)
 def fixture(self,persist=True):return base.GeneratedFragmentPGTests.fixture(self,persist=persist)
 def call(self,f,apply=False):return reviewed.quarantine_invalid_derivations(f['run'],apply=apply)
 def rows(self,f):return {k:db.one('SELECT * FROM '+t+' WHERE '+key+'=%s',(rid,)) for k,t,key,rid in [('OBSERVATION','research_observations','id',f['oid']),('CLAIM','rq_claims','research_id',f['rid']),('QUANTITY','rq_quantities','research_id',f['rid'])]}
 def test_real_default_readonly_finite_preview_no_archive(self):
  f=self.fixture();before=db.one('SELECT count(*) n FROM corpus_record_archive')['n'];out=self.call(f)
  self.assertFalse(out['apply']);self.assertEqual(out['eligible_unique_ids'],[f['rid']]);self.assertEqual(out['eligible_derived_rows'],3);self.assertEqual(out['new_derived_rows_quarantined'],0);self.assertEqual(out['blocked_ids'],[]);self.assertEqual(before,db.one('SELECT count(*) n FROM corpus_record_archive')['n'])
 def test_archive_first_three_derivations_originals_and_external_views_preserved(self):
  f=self.fixture();old=self.rows(f);a=db.one('SELECT * FROM articles WHERE id=%s',(f['article']['id'],));v=db.one('SELECT * FROM article_versions WHERE article_id=%s',(a['id'],));editorial=db.one("SELECT id FROM cq_active_observations WHERE document_id=%s AND paragraph_id='p2'",(f['doc']['id'],))
  out=self.call(f,True);self.assertEqual(out['new_derived_rows_quarantined'],3);self.assertEqual(out['physical_rows_deleted'],0)
  for kind,table,key,rid in [('OBSERVATION','observations','id',f['oid']),('CLAIM','claims','research_id',f['rid']),('QUANTITY','quantities','research_id',f['rid'])]:
   state=cq.quality_state(kind,rid);self.assertEqual(state['quality_status'],'QUARANTINED');self.assertEqual(state['reason_code'],reviewed.INVALID_DERIVATION_REASON);self.assertIsNone(db.one('SELECT * FROM cq_active_'+table+' WHERE '+key+'=%s',(rid,)))
   archive=db.one('SELECT * FROM corpus_record_archive WHERE decision_id=%s AND record_type=%s AND record_id=%s',(state['decision_id'],kind,rid));self.assertEqual(archive['full_row'],json.loads(cq.canonical(old[kind])));self.assertTrue(Path(archive['snapshot_path']).is_file())
  self.assertEqual(old,self.rows(f));self.assertEqual(a,db.one('SELECT * FROM articles WHERE id=%s',(a['id'],)));self.assertEqual(v,db.one('SELECT * FROM article_versions WHERE article_id=%s',(a['id'],)));self.assertIsNotNone(db.one('SELECT * FROM cq_active_observations WHERE id=%s',(editorial['id'],)))
 def test_idempotent_replay_has_no_new_archive(self):
  f=self.fixture();self.call(f,True);before=db.one('SELECT count(*) n FROM corpus_record_archive')['n'];out=self.call(f,True);self.assertEqual(out['eligible_derived_rows'],0);self.assertEqual(out['new_derived_rows_quarantined'],0);self.assertIsNone(out['supplement_id']);self.assertEqual(len(out['skipped_identical_archived_QUARANTINED_rows']),3);self.assertEqual(before,db.one('SELECT count(*) n FROM corpus_record_archive')['n'])
 def test_already_REMOVED_never_changed_or_rearchived(self):
  f=self.fixture();fragment.withdraw_proven_generated_fragments(f['run'],f['path'],apply=True);before=db.rows('SELECT * FROM corpus_record_state ORDER BY record_type,record_id');out=self.call(f,True);self.assertEqual(out['new_derived_rows_quarantined'],0);self.assertEqual(len(out['skipped_already_REMOVED_rows']),3);self.assertEqual(before,db.rows('SELECT * FROM corpus_record_state ORDER BY record_type,record_id'))
 def test_valid_UNVERIFIED_without_persisted_INVALID_not_targeted(self):
  f=self.fixture(persist=False);before=self.rows(f);out=self.call(f,True);self.assertEqual(out['candidate_invalid_ids'],0);self.assertEqual(out['new_derived_rows_quarantined'],0);self.assertEqual(before,self.rows(f));self.assertIsNotNone(db.one('SELECT * FROM cq_active_claims WHERE research_id=%s',(f['rid'],)))
 def test_current_PRIMARY_on_any_component_blocks_entire_chain(self):
  for table,key,target in [('rq_claims','research_id','rid'),('research_observations','id','oid'),('rq_quantities','research_id','rid')]:
   with self.subTest(table=table):
    f=self.fixture()
    with db.connection() as c:c.execute("UPDATE "+table+" SET verification_status='PRIMARY_DISCLOSURE_CONFIRMED' WHERE "+key+"=%s",(f[target],))
    before=db.one('SELECT count(*) n FROM corpus_record_archive')['n'];out=self.call(f,True);self.assertEqual(out['eligible_derived_rows'],0);self.assertTrue(any(x['research_id']==f['rid'] and 'protected' in x['reason'] for x in out['blocked_ids']));self.assertEqual(before,db.one('SELECT count(*) n FROM corpus_record_archive')['n'])
 def test_later_PRIMARY_case_protected_even_if_rows_UNVERIFIED(self):
  f=self.fixture();iid=uuid.uuid4().hex
  with db.connection() as c:
   c.execute("INSERT INTO rq_imports(id,packet_hash,source_path,case_count,receipt) VALUES(%s,%s,%s,1,'{}')",(iid,uuid.uuid4().hex,str(self.out)))
   c.execute("INSERT INTO rq_cases(id,research_id,import_id,cohort,outcome,conclusion,comparison,evidence_count,packet_case,created_at) VALUES(%s,%s,%s,'commercialization','PRIMARY_DISCLOSURE_CONFIRMED','Synthetic isolated subsequent confirmation guard','{}',0,'{}',clock_timestamp())",(uuid.uuid4().hex,f['rid'],iid))
  out=self.call(f,True);self.assertEqual(out['eligible_derived_rows'],0);self.assertIn('protected',out['blocked_ids'][0]['reason'])
 def test_actual_transcript_SHA_mismatch_blocks_no_mutation(self):
  f=self.fixture();l=db.one('SELECT * FROM qv_local_reviews WHERE run_id=%s',(f['run'],));Path(l['review_path']).write_bytes(Path(l['review_path']).read_bytes()+b' ');out=self.call(f,True);self.assertEqual(out['eligible_derived_rows'],0);self.assertIn('transcript SHA',out['blocked_ids'][0]['reason'])
 def test_wrong_document_URL_blocks_even_when_legacy_review_omits_URL(self):
  f=self.fixture()
  with db.connection() as c:c.execute("UPDATE research_documents SET url='https://wrong.synthetic.example.test/' WHERE id=%s",(f['doc']['id'],))
  out=self.call(f,True);self.assertEqual(out['eligible_derived_rows'],0);self.assertIn('document',out['blocked_ids'][0]['reason'])
 def test_explicit_wrong_review_URL_blocks_legacy_compatibility(self):
  f=base.GeneratedFragmentPGTests.fixture(self,mutate=lambda rv:rv.update(source_url='https://wrong.synthetic.example.test/'))
  out=self.call(f,True);self.assertEqual(out['eligible_derived_rows'],0);self.assertIn('source URL',out['blocked_ids'][0]['reason'])
 def test_prior_other_quantity_quarantine_only_two_newly_active_rows(self):
  f=self.fixture();row=db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(f['rid'],));cq.review_supplement([{'record_type':'QUANTITY','record_id':f['rid'],'row':row,'table':'rq_quantities'}],lambda rec:cq.verdict('QUARANTINED','SYNTHETIC_PRIOR_QUANT_ONLY','Isolated prior fixture, no world fact claim'),'isolated-test-only','synthetic-prior-quantity-'+uuid.uuid4().hex)
  out=self.call(f,True);self.assertEqual(out['new_derived_rows_quarantined'],3);self.assertEqual(out['new_active_rows_quarantined'],2)
if __name__=='__main__':unittest.main()
