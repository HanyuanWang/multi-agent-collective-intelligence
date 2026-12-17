"""Evidence roles are per edge: disposable PG fixtures, no production or network."""
import copy,hashlib,json,unittest,uuid
from pathlib import Path
from tests import test_research_quality as base
from tests.test_research_quality import db,quality,ROOT
import wi_research_source_roles as roles

class EvidenceRoleUnitTests(unittest.TestCase):
 def test_effective_role_never_promotes_physical_file(self):
  source={'source_type':'secondary_media'}
  self.assertEqual(roles.effective_role({'evidence_source_role':'original_research_report'},source),'original_research_report')
  self.assertEqual(source['source_type'],'secondary_media')
 def test_legacy_fallback_and_explicit_empty_rejected(self):
  self.assertEqual(roles.effective_role({}, {'source_type':'secondary_media'}),'secondary_media')
  with self.assertRaises(ValueError):roles.effective_role({'evidence_source_role':''},{'source_type':'secondary_media'})
 def test_future_import_role_preserves_exact_reviewed_source_role(self):
  self.assertEqual(roles.evidence_role({'source_type':'official_financial'}),'official_financial')
  for value in [None,'',42,'official financial','PRIMARY; DROP']:
   with self.subTest(value=value),self.assertRaises(ValueError):roles.evidence_role({'source_type':value})

class EvidenceRolePGTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):base.ResearchQualityPGTests.setUpClass.__func__(cls)
 @classmethod
 def tearDownClass(cls):base.ResearchQualityPGTests.tearDownClass.__func__(cls)
 def fixture(self):
  a,d,o=base.ResearchQualityPGTests.fixture(self)
  p,packet=base.ResearchQualityPGTests.packet(self,o,outcome='UNVERIFIED')
  packet['cases'][0]['external_evidence'][0]['source']['source_type']='secondary_media'
  p.write_text(json.dumps(packet,ensure_ascii=False),'utf-8');one=quality.import_packet(p)
  p2=self.out/(uuid.uuid4().hex+'-primary-packet.json')
  second=copy.deepcopy(packet);second['cases'][0].update(outcome='PRIMARY_DISCLOSURE_CONFIRMED',conclusion='Isolated fixture original compiler aggregate, not independent')
  second['cases'][0]['external_evidence'][0]['source']['source_type']='official_financial'
  p2.write_text(json.dumps(second,ensure_ascii=False),'utf-8');two=quality.import_packet(p2)
  rid=quality.ensure_claim(o['id']);run='isolated-role-'+uuid.uuid4().hex
  with db.connection() as c:
   c.execute("INSERT INTO qv_runs(run_id,cohort_sha256,cohort_path,expected_count) VALUES(%s,%s,%s,1)",(run,hashlib.sha256(rid.encode()).hexdigest(),str(p)))
   c.execute("INSERT INTO qv_items(run_id,research_id,ordinal,original_status,priority,body_complete,source_url,source_snapshot) VALUES(%s,%s,1,'UNVERIFIED','P0',true,%s,'{}')",(run,rid,a['url']))
  # Simulate rows imported before 026. The integrated importer correctly stores
  # roles now, so legacy backfill fixtures alone explicitly restore old NULL.
  with db.connection() as c:c.execute('UPDATE rq_external_evidence SET evidence_source_role=NULL WHERE case_id=ANY(%s)',([one['case_ids'][0],two['case_ids'][0]],))
  return {'rid':rid,'run':run,'packet1':p,'packet2':p2,'case1':one['case_ids'][0],'case2':two['case_ids'][0]}
 def plan(self,f,**kw):return roles.backfill_source_roles(f['run'],case_ids=[f['case1'],f['case2']],**kw)
 def edge(self,f,cid=None):return db.one('SELECT * FROM rq_external_evidence WHERE case_id=%s',(cid or f['case2'],))
 def test_default_preview_two_roles_one_source_no_mutation(self):
  f=self.fixture();before=db.one('SELECT count(*) n FROM rq_source_role_archive')['n'];p=self.plan(f)
  self.assertFalse(p['apply']);self.assertEqual(p['scanned_edges'],2);self.assertEqual(len(p['changes']),2);self.assertEqual(len(p['physical_role_collisions']),1);self.assertEqual(p['blocked'],[]);self.assertEqual(p['new_edge_roles'],0)
  self.assertEqual(before,db.one('SELECT count(*) n FROM rq_source_role_archive')['n'])
  self.assertIsNone(self.edge(f)['evidence_source_role'])
 def test_apply_archive_first_keeps_physical_source_and_fact_rows(self):
  f=self.fixture();e=self.edge(f);source=db.one('SELECT * FROM rq_sources WHERE id=%s',(e['source_id'],));claim=db.one('SELECT * FROM rq_claims WHERE research_id=%s',(f['rid'],));qty=db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(f['rid'],));p=self.plan(f)
  applied=self.plan(f,apply=True,expected_plan_sha256=p['plan_sha256'])
  self.assertEqual(applied['new_edge_roles'],2);self.assertEqual(applied['archive_rows'],2)
  self.assertEqual(self.edge(f)['evidence_source_role'],'official_financial');self.assertEqual(self.edge(f,f['case1'])['evidence_source_role'],'secondary_media')
  self.assertEqual(source,db.one('SELECT * FROM rq_sources WHERE id=%s',(e['source_id'],)))
  self.assertEqual(claim,db.one('SELECT * FROM rq_claims WHERE research_id=%s',(f['rid'],)));self.assertEqual(qty,db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(f['rid'],)))
  archive=db.one('SELECT * FROM rq_source_role_archive WHERE evidence_id=%s',(e['id'],));self.assertIsNone(archive['before_row']['evidence_source_role']);self.assertEqual(archive['after_row']['evidence_source_role'],'official_financial');self.assertEqual(archive['packet_sha256'],hashlib.sha256(f['packet2'].read_bytes()).hexdigest())
 def test_fresh_repeat_is_idempotent(self):
  f=self.fixture();p=self.plan(f);self.plan(f,apply=True,expected_plan_sha256=p['plan_sha256']);before=db.one('SELECT count(*) n FROM rq_source_role_archive')['n'];p2=self.plan(f);self.assertEqual(p2['changes'],[]);self.assertEqual(len(p2['already_bound']),2)
  self.assertEqual(self.plan(f,apply=True,expected_plan_sha256=p2['plan_sha256'])['new_edge_roles'],0);self.assertEqual(before,db.one('SELECT count(*) n FROM rq_source_role_archive')['n'])
 def test_apply_without_reviewed_plan_rejected(self):
  f=self.fixture()
  for expected in [None,'0'*64]:
   with self.subTest(expected=expected),self.assertRaisesRegex(ValueError,'SHA'):self.plan(f,apply=True,expected_plan_sha256=expected)
  self.assertIsNone(self.edge(f)['evidence_source_role'])
 def test_packet_SHA_tamper_blocks_and_atomic_apply_rejected(self):
  f=self.fixture();f['packet2'].write_bytes(f['packet2'].read_bytes()+b' ');p=self.plan(f);self.assertTrue(any('packet SHA' in x['reason'] for x in p['blocked']))
  with self.assertRaisesRegex(ValueError,'blocked'):self.plan(f,apply=True,expected_plan_sha256=p['plan_sha256'])
  self.assertIsNone(self.edge(f,f['case1'])['evidence_source_role'])
 def test_stored_case_different_from_actual_packet_rejected(self):
  f=self.fixture()
  with db.connection() as c:c.execute("UPDATE rq_cases SET packet_case=jsonb_set(packet_case,'{conclusion}','\"tampered\"') WHERE id=%s",(f['case2'],))
  self.assertTrue(any('Stored case' in x['reason'] for x in self.plan(f)['blocked']))
 def test_edge_quote_location_relation_all_bind_to_exact_packet(self):
  for field,value in [('quote','Absent fabricated text'),('location','different locator'),('relation','CONFLICTS'),('reason','altered rationale'),('independence_group','wrong group')]:
   with self.subTest(field=field):
    f=self.fixture()
    with db.connection() as c:c.execute('UPDATE rq_external_evidence SET '+field+'=%s WHERE case_id=%s',(value,f['case2']))
    self.assertTrue(any('exactly one' in x['reason'] for x in self.plan(f)['blocked']))
 def test_wrong_physical_source_URL_or_text_rejected(self):
  for field,value in [('url','https://wrong.synthetic.example.test/'),('source_text','wrong source text'),('raw_sha256','0'*64)]:
   with self.subTest(field=field):
    f=self.fixture()
    with db.connection() as c:c.execute('UPDATE rq_sources SET '+field+'=%s WHERE id=%s',(value,self.edge(f)['source_id']))
    self.assertTrue(any('identity' in x['reason'] for x in self.plan(f)['blocked']))
 def test_actual_raw_file_tamper_rejected(self):
  f=self.fixture();s=db.one('SELECT * FROM rq_sources WHERE id=%s',(self.edge(f)['source_id'],));Path(s['raw_path']).write_bytes(Path(s['raw_path']).read_bytes()+b' ')
  self.assertTrue(any('SHA256' in x['reason'] for x in self.plan(f)['blocked']))
 def test_existing_different_edge_role_cannot_be_overwritten(self):
  f=self.fixture()
  with db.connection() as c:c.execute("UPDATE rq_external_evidence SET evidence_source_role='secondary_media' WHERE case_id=%s",(f['case2'],))
  self.assertTrue(any('explicit correction' in x['reason'] for x in self.plan(f)['blocked']))
 def test_packet_path_outside_acceptance_rejected(self):
  f=self.fixture()
  with db.connection() as c:c.execute('UPDATE rq_imports SET source_path=%s WHERE id=(SELECT import_id FROM rq_cases WHERE id=%s)',(str(ROOT/'wi_db.py'),f['case2']))
  self.assertTrue(any('D-disk' in x['reason'] for x in self.plan(f)['blocked']))
 def test_explicit_finite_case_filter_avoids_unrequested_case(self):
  f=self.fixture();p=roles.backfill_source_roles(f['run'],case_ids=[f['case2']]);self.assertEqual(p['scanned_edges'],1);self.assertEqual(p['changes'][0]['case_id'],f['case2'])
  with self.assertRaises(ValueError):roles.backfill_source_roles(f['run'],case_ids=[])
 def test_unknown_requested_case_is_blocked_not_silently_empty_success(self):
  f=self.fixture();p=roles.backfill_source_roles(f['run'],case_ids=[f['case2'],'absent-case-id'])
  self.assertEqual(p['scanned_edges'],1);self.assertEqual(len(p['blocked']),1);self.assertEqual(p['blocked'][0]['case_id'],'absent-case-id')
  with self.assertRaisesRegex(ValueError,'blocked'):roles.backfill_source_roles(f['run'],case_ids=[f['case2'],'absent-case-id'],apply=True,expected_plan_sha256=p['plan_sha256'])
  self.assertIsNone(self.edge(f)['evidence_source_role'])
 def test_finite_edge_filter_only_binds_requested_real_collision(self):
  f=self.fixture();edge=self.edge(f);p=roles.backfill_source_roles(f['run'],case_ids=[f['case2']],evidence_ids=[edge['id']])
  self.assertEqual(p['scanned_edges'],1);self.assertEqual(len(p['changes']),1);self.assertEqual(p['changes'][0]['corrected_role'],'official_financial')
  applied=roles.backfill_source_roles(f['run'],case_ids=[f['case2']],evidence_ids=[edge['id']],apply=True,expected_plan_sha256=p['plan_sha256'])
  self.assertEqual(applied['new_edge_roles'],1);self.assertIsNone(self.edge(f,f['case1'])['evidence_source_role'])
 def test_unknown_or_failed_READ_edge_never_silently_migrated(self):
  f=self.fixture();eid=self.edge(f)['id'];p=roles.backfill_source_roles(f['run'],evidence_ids=['unknown-edge']);self.assertEqual(len(p['blocked']),1)
  with db.connection() as c:c.execute("UPDATE rq_sources SET access_status='READ_FAILED' WHERE id=%s",(self.edge(f)['source_id'],))
  p=roles.backfill_source_roles(f['run'],evidence_ids=[eid]);self.assertEqual(p['scanned_edges'],0);self.assertEqual(len(p['blocked']),1)
  with self.assertRaisesRegex(ValueError,'blocked'):roles.backfill_source_roles(f['run'],evidence_ids=[eid],apply=True,expected_plan_sha256=p['plan_sha256'])
 def test_whole_current_discovery_detects_forward_and_reverse_context(self):
  f=self.fixture()
  with db.connection() as c:c.execute("UPDATE qv_items SET case_id=%s,reviewed_outcome='PRIMARY_DISCLOSURE_CONFIRMED',reviewed_at=now() WHERE run_id=%s",(f['case2'],f['run']))
  out=roles.discover_current_read_role_collisions(f['run']);self.assertEqual(len(out['candidate_rows']),1);self.assertEqual(out['candidate_rows'][0]['packet_source_role'],'official_financial')
  with db.connection() as c:
   c.execute("UPDATE rq_sources SET source_type='official_financial' WHERE id=%s",(self.edge(f)['source_id'],))
   c.execute("UPDATE qv_items SET case_id=%s,reviewed_outcome='UNVERIFIED' WHERE run_id=%s",(f['case1'],f['run']))
  out=roles.discover_current_read_role_collisions(f['run']);self.assertEqual(len(out['candidate_rows']),1);self.assertEqual(out['candidate_rows'][0]['packet_source_role'],'secondary_media');self.assertEqual(out['candidate_rows'][0]['physical_source_type'],'official_financial')
 def test_failed_source_and_preserved_local_old_case_are_not_current_READ_collisions(self):
  f=self.fixture()
  with db.connection() as c:c.execute("UPDATE qv_items SET case_id=%s,reviewed_outcome='METRIC_ROLE_CORRECTED',reviewed_at=now() WHERE run_id=%s",(f['case2'],f['run']))
  self.assertEqual(roles.discover_current_read_role_collisions(f['run'])['candidate_rows'],[])
  with db.connection() as c:
   c.execute("UPDATE qv_items SET reviewed_outcome='PRIMARY_DISCLOSURE_CONFIRMED' WHERE run_id=%s",(f['run'],))
   c.execute("UPDATE rq_sources SET access_status='READ_FAILED' WHERE id=%s",(self.edge(f)['source_id'],))
  self.assertEqual(roles.discover_current_read_role_collisions(f['run'])['candidate_rows'],[])
if __name__=='__main__':unittest.main()
