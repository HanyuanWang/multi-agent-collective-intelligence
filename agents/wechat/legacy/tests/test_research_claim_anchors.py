"""No-HTTP disposable PG tests for persistent immutable claim anchors."""
import copy,unittest,uuid,threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from tests import test_quantitative_immutable_current_projection as projection
from tests import test_research_quality as original
from tests.test_quantitative_immutable_current_projection import db,quality
import wi_research_claim_anchors as anchors
import wi_corpus_quality as cq
from wi_industry_store import CURRENT

class ClaimAnchorPGTests(unittest.TestCase):
 setUpClass=classmethod(projection.ImmutableCurrentClaimProjectionTests.setUpClass.__func__)
 tearDownClass=classmethod(projection.ImmutableCurrentClaimProjectionTests.tearDownClass.__func__)
 fixture=projection.ImmutableCurrentClaimProjectionTests.fixture
 clone_document=projection.ImmutableCurrentClaimProjectionTests.clone_document
 clone_observation=projection.ImmutableCurrentClaimProjectionTests.clone_observation
 def reanalysis(self):
  a,d,o,rid=self.fixture();nd=self.clone_document(d);no=self.clone_observation(o,nd)
  return a,d,o,rid,nd,no
 def state(self,rid,status='QUARANTINED',quantity_only=False):
  rows=[]
  for kind,table in [('CLAIM','rq_claims'),('QUANTITY','rq_quantities')]:
   if quantity_only and kind=='CLAIM':continue
   row=db.one('SELECT * FROM '+table+' WHERE research_id=%s',(rid,))
   rows.append({'record_type':kind,'record_id':rid,'row':row,'table':table})
  cq.review_supplement(rows,lambda r:cq.verdict(status,'SYNTHETIC_ANCHOR_FIXTURE','Isolated historical quality decision, no world truth'),'isolated-anchor-fixture','isolated-anchor-'+uuid.uuid4().hex)
 def test_automatic_selection_cannot_rebuild_active_removed_or_quarantined_anchor(self):
  for state in ['ACTIVE','REMOVED','QUARANTINED']:
   with self.subTest(state=state):
    a,d,o,rid,nd,no=self.reanalysis()
    if state!='ACTIVE':self.state(rid,state)
    sql=CURRENT+"SELECT o.id FROM current JOIN cq_active_observations o ON o.document_id=current.id WHERE current.id=%s AND NOT EXISTS(SELECT 1 FROM rq_claims q WHERE q.observation_id=o.id) AND "+anchors.not_previously_anchored_sql()
    self.assertEqual(db.rows(sql,(nd['id'],)),[])
 def test_direct_new_observation_rejected_without_reusing_old_id_or_broadcasting_P(self):
  a,d,o,rid,nd,no=self.reanalysis()
  with db.connection() as c:c.execute("UPDATE rq_claims SET verification_status='PRIMARY_DISCLOSURE_CONFIRMED' WHERE research_id=%s",(rid,))
  before=db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,))
  with self.assertRaises(anchors.ClaimAnchorAlreadyExists) as caught:quality.ensure_claim(no['id'])
  self.assertEqual(caught.exception.existing_research_id,rid);self.assertIsNone(db.one('SELECT * FROM rq_claims WHERE observation_id=%s',(no['id'],)));self.assertEqual(before,db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,)))
 def test_same_original_observation_idempotent_never_reactivates_quarantined_quantity(self):
  a,d,o,rid=self.fixture();self.state(rid,quantity_only=True);before=db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,));state=cq.quality_state('QUANTITY',rid)
  self.assertEqual(quality.ensure_claim(o['id']),rid);self.assertEqual(before,db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,)));self.assertEqual(state,cq.quality_state('QUANTITY',rid))
 def test_invalid_or_nonmeasurement_preserves_old_claim_and_quantity_disposition(self):
  a,d,o,rid,nd,no=self.reanalysis();self.state(rid,quantity_only=True);before=db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,))
  with self.assertRaises(anchors.ClaimAnchorAlreadyExists):quality.ensure_claim(no['id'])
  self.assertEqual(before,db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,)));self.assertIsNotNone(db.one('SELECT * FROM cq_active_claims WHERE research_id=%s',(rid,)));self.assertIsNone(db.one('SELECT * FROM cq_active_quantities WHERE research_id=%s',(rid,)))
 def test_same_quote_different_field_is_not_suppressed(self):
  a,d,o,rid=self.fixture();nd=self.clone_document(d);no=self.clone_observation(o,nd,field='Synthetic_distinct_research_type');new=quality.ensure_claim(no['id']);self.assertNotEqual(new,rid)
 def test_same_quote_different_literal_is_not_suppressed(self):
  a,d,o,rid=self.fixture();nd=self.clone_document(d);data=copy.deepcopy(o['data']);data['raw_value']='2025';no=self.clone_observation(o,nd,data=data)
  with db.connection() as c:self.assertIsNone(anchors.find_existing_claim_anchor(no['id'],c))
 def test_different_paragraph_or_article_version_or_body_hash_never_inherits_anchor(self):
  for change in ['paragraph','version','content_hash','document_hash']:
   with self.subTest(change=change):
    a,d,o,rid=self.fixture();kwargs={}
    if change=='version':kwargs['source_version']=d['source_version']+1
    if change in ['content_hash','document_hash']:
     prov=copy.deepcopy(db.one('SELECT provenance FROM research_documents WHERE id=%s',(d['id'],))['provenance']);prov['source_content_hash' if change=='content_hash' else 'article_document_hash']='f'*64;kwargs['provenance']=prov
    nd=self.clone_document(d,**kwargs);no=self.clone_observation(o,nd,**({'paragraph_id':'p_other'} if change=='paragraph' else {}))
    with db.connection() as c:self.assertIsNone(anchors.find_existing_claim_anchor(no['id'],c))
 def test_corrupted_old_quote_hash_or_offset_cannot_authorize_suppression(self):
  for field,value in [('quote_sha256','0'*64),('character_end',1)]:
   with self.subTest(field=field):
    a,d,o,rid,nd,no=self.reanalysis()
    with db.connection() as c:c.execute('UPDATE rq_claims SET evidence_location=jsonb_set(evidence_location,%s,%s) WHERE research_id=%s',('{'+field+'}',db.Jsonb(value),rid))
    with db.connection() as c:self.assertIsNone(anchors.find_existing_claim_anchor(no['id'],c))
 def test_concurrent_two_new_observation_ids_create_only_one_canonical_claim(self):
  a,d,o=original.ResearchQualityPGTests.fixture(self);nd1=self.clone_document(d);no1=self.clone_observation(o,nd1);nd2=self.clone_document(nd1);no2=self.clone_observation(o,nd2)
  barrier=threading.Barrier(2);real=anchors.guard_claim_creation
  def guarded(*args):barrier.wait(timeout=10);return real(*args)
  def run(oid):
   try:return ('created',quality.ensure_claim(oid))
   except anchors.ClaimAnchorAlreadyExists as e:return ('blocked',e.existing_research_id)
  with patch.object(quality,'guard_claim_creation',side_effect=guarded):
   with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(run,[no1['id'],no2['id']]))
  self.assertEqual(sorted(x[0] for x in results),['blocked','created']);self.assertEqual(results[0][1],results[1][1]);self.assertEqual(db.one('SELECT count(*) n FROM rq_claims WHERE observation_id=ANY(%s)',([no1['id'],no2['id']],))['n'],1)

 def _existing_claim_parent_guard(self,metadata):
  from pathlib import Path
  a,d,o,rid=self.fixture()
  self.out=Path(quality.ROOT)/'acceptance'/'quantitative-all-5138-20261106'/'primary730-review'/'anchor-isolated-tests'/db.SCHEMA
  self.out.mkdir(parents=True,exist_ok=True)
  packet_path,packet=original.ResearchQualityPGTests.packet(self,o,outcome='PRIMARY_DISCLOSURE_CONFIRMED')
  with db.connection() as c:
   c.execute("UPDATE rq_quantities SET measurement_basis='Isolated already corrected value must not be rewritten' WHERE research_id=%s",(rid,))
   c.execute('UPDATE research_documents SET body_complete=%s,metadata_only=%s WHERE id=%s',(True if metadata else False,metadata,d['id']))
  before_claim=db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,));before_quantity=db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,));cases_before=db.one('SELECT count(*) n FROM rq_cases')['n']
  self.assertTrue(before_claim['body_complete'])
  with self.assertRaisesRegex(ValueError,'Metadata'):quality.ensure_claim(o['id'])
  with self.assertRaisesRegex(ValueError,'Metadata'):quality.import_packet(packet_path)
  self.assertEqual(before_claim,db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,)));self.assertEqual(before_quantity,db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,)));self.assertEqual(cases_before,db.one('SELECT count(*) n FROM rq_cases')['n'])
 def test_existing_claim_parent_body_false_still_rejects_ensure_and_new_P_packet(self):
  self._existing_claim_parent_guard(False)
 def test_existing_claim_parent_metadata_true_still_rejects_ensure_and_new_P_packet(self):
  self._existing_claim_parent_guard(True)

class FutureEvidenceRoleIntegrationPGTests(unittest.TestCase):
 setUpClass=classmethod(original.ResearchQualityPGTests.setUpClass.__func__)
 tearDownClass=classmethod(original.ResearchQualityPGTests.tearDownClass.__func__)
 def imported_twice(self,role):
  a,d,o=original.ResearchQualityPGTests.fixture(self);p,packet=original.ResearchQualityPGTests.packet(self,o,outcome='UNVERIFIED')
  packet['cases'][0]['external_evidence'][0]['source']['source_type']='secondary_media';original.ResearchQualityPGTests.write(self,p,packet);quality.import_packet(p)
  second=copy.deepcopy(packet);second['cases'][0]['conclusion']='Synthetic per-edge original role';second['cases'][0]['external_evidence'][0]['source']['source_type']=role
  p2=self.out/(uuid.uuid4().hex+'-role-integration.json');original.ResearchQualityPGTests.write(self,p2,second);result=quality.import_packet(p2)
  return o,result['case_ids'][0]
 def test_importer_persists_role_and_case_view_reports_both_roles(self):
  o,cid=self.imported_twice('official_financial');e=db.one('SELECT e.*,s.source_type FROM rq_external_evidence e JOIN rq_sources s ON s.id=e.source_id WHERE e.case_id=%s',(cid,));self.assertEqual(e['evidence_source_role'],'official_financial');self.assertEqual(e['source_type'],'secondary_media')
  case=next(x for x in quality.cases(limit=200)['items'] if x['id']==cid);edge=case['external_evidence'][0];self.assertEqual(edge['source_type'],'official_financial');self.assertEqual(edge['physical_source_type'],'secondary_media')
 def test_linked_report_stat_uses_effective_READ_edge_role(self):
  before=quality.overview()['quality']['linked_primary_papers_reports'];o,cid=self.imported_twice('original_research_report');self.assertEqual(quality.overview()['quality']['linked_primary_papers_reports'],before+1)
 def test_failed_source_no_longer_counts_as_linked_original_report(self):
  o,cid=self.imported_twice('original_research_report');before=quality.overview()['quality']['linked_primary_papers_reports']
  with db.connection() as c:c.execute("UPDATE rq_sources SET access_status='READ_FAILED' WHERE id=(SELECT source_id FROM rq_external_evidence WHERE case_id=%s)",(cid,))
  self.assertEqual(quality.overview()['quality']['linked_primary_papers_reports'],before-1)
if __name__=='__main__':unittest.main()
