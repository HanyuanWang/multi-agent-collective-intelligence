"""No-HTTP, disposable-PG proof that reanalysis cannot discard or borrow review evidence."""
import copy,sys,unittest,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_research_quality as quality
from tests import test_quantitative_effective_body_projection as bodytests

class ImmutableCurrentClaimProjectionTests(unittest.TestCase):
 setUpClass=classmethod(bodytests.EffectiveClaimBodyProjectionPGTests.setUpClass.__func__)
 tearDownClass=classmethod(bodytests.EffectiveClaimBodyProjectionPGTests.tearDownClass.__func__)
 fixture=bodytests.EffectiveClaimBodyProjectionPGTests.fixture
 change_document=bodytests.EffectiveClaimBodyProjectionPGTests.change_document
 snapshot=bodytests.EffectiveClaimBodyProjectionPGTests.snapshot
 def clone_document(self,d,**changes):
  row=dict(db.one('SELECT * FROM research_documents WHERE id=%s',(d['id'],)))
  row.update(id=db.uid(),revision=row['revision']+1,analyzer_version='industry-evidence-rules-9.99',source_hash=uuid.uuid4().hex+uuid.uuid4().hex)
  row.update(changes)
  columns=list(row);vals=[db.Jsonb(row[k]) if isinstance(row[k],(dict,list)) else row[k] for k in columns]
  with db.connection() as c:c.execute('INSERT INTO research_documents('+','.join(columns)+') VALUES('+','.join(['%s']*len(columns))+')',vals)
  return row
 def clone_observation(self,o,d,**changes):
  row=dict(db.one('SELECT * FROM research_observations WHERE id=%s',(o['id'],)));row.update(id=db.uid(),document_id=d['id']);row.update(changes)
  cols=list(row);vals=[db.Jsonb(row[k]) if isinstance(row[k],(dict,list)) else row[k] for k in cols]
  with db.connection() as c:c.execute('INSERT INTO research_observations('+','.join(cols)+') VALUES('+','.join(['%s']*len(cols))+')',vals)
  return row
 def legacy_duplicate_claim(self,newobs,oldrid):
  # Deliberately seed pre-existing historical duplicate rows in disposable PG.
  # Production ensure_claim must now reject creating this duplicate anchor.
  from wi_industry_store import digest
  row=dict(db.one('SELECT * FROM rq_claims WHERE research_id=%s',(oldrid,)))
  rid=digest(['rq-claim',newobs['id']])[:32]
  row.update(research_id=rid,observation_id=newobs['id'],document_id=newobs['document_id'],verification_status='UNVERIFIED',verified_at=None)
  row.pop('created_at',None);cols=list(row);vals=[db.Jsonb(row[k]) if isinstance(row[k],(dict,list)) else row[k] for k in cols]
  with db.connection() as c:c.execute('INSERT INTO rq_claims('+','.join(cols)+') VALUES('+','.join(['%s']*len(cols))+')',vals)
  return rid
 def actual_case(self,rid,outcome,when):
  iid=db.uid()
  with db.connection() as c:
   c.execute("INSERT INTO rq_imports(id,packet_hash,source_path,case_count,receipt) VALUES(%s,%s,'synthetic-isolated-review',1,'{}')",(iid,uuid.uuid4().hex))
   c.execute("INSERT INTO rq_cases(id,research_id,import_id,cohort,outcome,conclusion,comparison,evidence_count,packet_case,created_at) VALUES(%s,%s,%s,'commercialization',%s,'Synthetic isolated review chronology only','{}',0,'{}',%s)",(db.uid(),rid,iid,outcome,when))
   c.execute('UPDATE rq_claims SET verification_status=%s WHERE research_id=%s',(outcome,rid))
 def actual_local(self,rid,when):
  run=db.uid()
  with db.connection() as c:
   c.execute("INSERT INTO qv_runs(run_id,cohort_sha256,cohort_path,expected_count) VALUES(%s,%s,'synthetic-isolated-chronology',1)",(run,'0'*64))
   c.execute("INSERT INTO qv_items(run_id,research_id,ordinal,original_status,priority,body_complete,source_url,source_snapshot) VALUES(%s,%s,0,'UNVERIFIED','P0',true,'https://synthetic.example.test/','{}')",(run,rid))
   c.execute("INSERT INTO qv_local_reviews(review_id,run_id,research_id,decision,reason,original_evidence,full_context,evidence_location,review_path,review_file_sha256,original_snapshot_sha256,created_at) VALUES(%s,%s,%s,'UNRESOLVED_NEEDS_PRIMARY','Synthetic chronology fixture','Synthetic','Synthetic','{}','synthetic-isolated-fixture',%s,%s,%s)",(db.uid(),run,rid,'0'*64,'0'*64,when))
 def projected(self,rid):
  with db.connection() as c:return c.execute(quality.CLAIM_CURRENT+'SELECT * FROM active_claims WHERE research_id=%s',(rid,)).fetchone()
 def test_same_immutable_body_reanalysis_restores_original_id_and_history(self):
  a,d,o,rid=self.fixture();before=self.snapshot(a,o,rid);new=self.clone_document(d)
  projected=self.projected(rid);self.assertIsNotNone(projected);self.assertEqual(projected['document_id'],d['id']);self.assertEqual(projected['projected_current_document_id'],new['id']);self.assertTrue(projected['body_complete']);self.assertEqual(self.snapshot(a,o,rid),before)
 def test_current_document_filter_finds_old_evidence_without_changing_original_document(self):
  a,d,o,rid=self.fixture();new=self.clone_document(d)
  result=quality.claims(document_id=new['id']);self.assertEqual(result['total'],1);self.assertEqual(result['items'][0]['research_id'],rid);self.assertEqual(result['items'][0]['document_id'],d['id'])
  self.assertEqual(quality.claims(document_id=d['id'])['total'],1)
 def test_changed_article_version_is_not_reused_even_with_equal_plain_text_hash(self):
  a,d,o,rid=self.fixture();old=db.one('SELECT * FROM research_documents WHERE id=%s',(d['id'],));self.clone_document(d,source_version=old['source_version']+1)
  self.assertIsNone(self.projected(rid));self.assertFalse(quality.claim_detail(rid)['body_complete']);self.assertTrue(quality.claim_detail(rid)['original_cached_body_complete'])
 def test_changed_content_hash_is_not_reused(self):
  a,d,o,rid=self.fixture();old=db.one('SELECT * FROM research_documents WHERE id=%s',(d['id'],));prov=copy.deepcopy(old['provenance']);prov['source_content_hash']='f'*64;self.clone_document(d,provenance=prov)
  self.assertIsNone(self.projected(rid));self.assertFalse(quality.claim_detail(rid)['body_complete'])
 def test_changed_document_hash_rejects_same_text_different_structure(self):
  a,d,o,rid=self.fixture();old=db.one('SELECT * FROM research_documents WHERE id=%s',(d['id'],));prov=copy.deepcopy(old['provenance']);prov['article_document_hash']='e'*64;self.clone_document(d,provenance=prov)
  self.assertIsNone(self.projected(rid));self.assertFalse(quality.claim_detail(rid)['body_complete'])
 def test_empty_hash_does_not_authorize_reuse(self):
  a,d,o,rid=self.fixture();old=db.one('SELECT * FROM research_documents WHERE id=%s',(d['id'],));prov=copy.deepcopy(old['provenance']);prov['source_content_hash']='';self.clone_document(d,provenance=prov)
  self.assertIsNone(self.projected(rid))
 def test_forged_original_evidence_location_is_rejected(self):
  a,d,o,rid=self.fixture();self.clone_document(d)
  with db.connection() as c:c.execute("UPDATE rq_claims SET evidence_location=jsonb_set(evidence_location,'{article_document_sha256}',%s) WHERE research_id=%s",(db.Jsonb('a'*64),rid))
  self.assertIsNone(self.projected(rid));self.assertFalse(quality.claim_detail(rid)['body_complete'])
 def test_new_analysis_cannot_revive_original_document_downgrade(self):
  a,d,o,rid=self.fixture();new=self.clone_document(d);self.change_document(d,False)
  self.assertFalse(self.projected(rid)['body_complete']);self.assertFalse(quality.claim_detail(rid)['body_complete']);self.assertEqual(quality.claims(document_id=new['id'],body_complete=True)['total'],0)
 def test_same_body_current_metadata_flag_vetoes_complete_cached_claim(self):
  a,d,o,rid=self.fixture();new=self.clone_document(d,metadata_only=True)
  self.assertFalse(self.projected(rid)['body_complete']);detail=quality.claim_detail(rid);self.assertFalse(detail['body_complete']);self.assertTrue(detail['original_cached_body_complete']);self.assertEqual(quality.claims(document_id=new['id'],body_complete=False)['total'],1)
 def test_later_actual_unverified_case_wins_over_older_primary(self):
  a,d,o,oldrid=self.fixture();self.actual_case(oldrid,'PRIMARY_DISCLOSURE_CONFIRMED','2026-01-01T00:00:00Z');new=self.clone_document(d);newobs=self.clone_observation(o,new);newrid=self.legacy_duplicate_claim(newobs,oldrid);self.actual_case(newrid,'UNVERIFIED','2026-01-02T00:00:00Z')
  self.assertIsNone(self.projected(oldrid));self.assertEqual(self.projected(newrid)['verification_status'],'UNVERIFIED')
  with db.connection() as c:rows=c.execute(quality.CASE_CURRENT+'SELECT outcome FROM latest_cases WHERE research_id=ANY(%s)',([oldrid,newrid],)).fetchall()
  self.assertEqual(rows,[{'outcome':'UNVERIFIED'}]);self.assertEqual(db.one('SELECT verification_status FROM rq_claims WHERE research_id=%s',(oldrid,))['verification_status'],'PRIMARY_DISCLOSURE_CONFIRMED')
 def test_later_actual_local_review_wins_over_older_primary(self):
  a,d,o,oldrid=self.fixture();self.actual_case(oldrid,'PRIMARY_DISCLOSURE_CONFIRMED','2026-01-01T00:00:00Z');new=self.clone_document(d);newobs=self.clone_observation(o,new);newrid=self.legacy_duplicate_claim(newobs,oldrid);self.actual_local(newrid,'2026-01-03T00:00:00Z')
  self.assertIsNone(self.projected(oldrid));self.assertEqual(self.projected(newrid)['verification_status'],'UNVERIFIED')
 def test_unreviewed_reanalysis_does_not_override_existing_actual_review(self):
  a,d,o,oldrid=self.fixture();self.actual_case(oldrid,'PRIMARY_DISCLOSURE_CONFIRMED','2026-01-01T00:00:00Z');new=self.clone_document(d);newobs=self.clone_observation(o,new);newrid=self.legacy_duplicate_claim(newobs,oldrid)
  self.assertIsNotNone(self.projected(oldrid));self.assertIsNone(self.projected(newrid))
 def test_same_sentence_different_research_type_is_not_merged(self):
  a,d,o,oldrid=self.fixture();new=self.clone_document(d);newobs=self.clone_observation(o,new,field='Synthetic_other_type');newrid=quality.ensure_claim(newobs['id'])
  self.assertIsNotNone(self.projected(oldrid));self.assertIsNotNone(self.projected(newrid))
 def test_current_observation_gap_is_real_anti_join_and_reuse_is_separate(self):
  a,d,o,rid=self.fixture();new=self.clone_document(d);self.clone_observation(o,new)
  with db.connection() as c:before=c.execute(quality.CURRENT_OBSERVATION_CHAIN_SQL+' AND current.identity_key=%s',(new['identity_key'],)).fetchone()
  self.assertEqual(before['current_body_observations'],1);self.assertEqual(before['unindexed_body_claims'],0);self.assertEqual(before['reused_immutable_body_observations'],1)
  self.clone_observation(o,new,field='Synthetic_new_unlinked_type')
  with db.connection() as c:after=c.execute(quality.CURRENT_OBSERVATION_CHAIN_SQL+' AND current.identity_key=%s',(new['identity_key'],)).fetchone()
  self.assertEqual(after['unindexed_body_claims'],1);self.assertEqual(after['reused_immutable_body_observations'],1)
if __name__=='__main__':unittest.main()
