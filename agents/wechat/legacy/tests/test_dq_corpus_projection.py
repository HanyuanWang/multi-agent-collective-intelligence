"""Real PostgreSQL isolation tests; no production data or external requests."""
import copy,sys,unittest,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_dq_reports as reports

class DQCorpusProjectionPGTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.previous=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=cls.schema;db.migrate()
 @classmethod
 def tearDownClass(cls):
  from psycopg import sql
  with db.connection() as c:c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
  db.SCHEMA=cls.previous
 def setUp(self):
  self.prefix=uuid.uuid4().hex;self.company=self.prefix+'c';self.event=self.prefix+'f';self.source=self.prefix+'s'
  self.cc=self.prefix+'cc';self.fc=self.prefix+'fc';self.ce=self.prefix+'ce';self.fe=self.prefix+'fe';self.run=self.prefix+'r';self.qrun=self.prefix+'q'
  with db.connection() as c:
   c.execute("INSERT INTO quality_runs(id,status,agent_version,window_start,window_end) VALUES(%s,'COMPLETED','synthetic-test-policy',now()-interval '1 day',now())",(self.run,))
   c.execute("INSERT INTO corpus_quality_runs(run_id,rule_version,mode,status) VALUES(%s,'synthetic-isolated-test','APPLY','COMPLETED')",(self.qrun,))
   c.execute('INSERT INTO companies(id,name) VALUES(%s,%s)',(self.company,'Synthetic company '+self.prefix))
   c.execute("INSERT INTO funding_events(id,event_key,company_name,round,amount_original,currency,data,evidence_group) VALUES(%s,%s,%s,'A','100','USD','{}',%s)",(self.event,self.event,'Synthetic company '+self.prefix,self.prefix))
   c.execute("INSERT INTO verified_entities(id,canonical_key,canonical_name,entity_type,website) VALUES(%s,%s,%s,'Company','https://synthetic.example.test')",(self.prefix+'v',self.prefix,'Synthetic company '+self.prefix))
   c.execute("INSERT INTO entity_assessments(id,run_id,raw_company_id,raw_name,status,identity_status,verified_entity_id) VALUES(%s,%s,%s,%s,'VERIFIED','VERIFIED',%s)",(self.prefix+'a',self.run,self.company,'Synthetic company '+self.prefix,self.prefix+'v'))
   c.execute("INSERT INTO verified_funding_events(id,run_id,raw_funding_event_id,verified_entity_id,status,fields,field_statuses,event_fingerprint) VALUES(%s,%s,%s,%s,'VERIFIED','{\"amount_original\":\"100\"}','{\"amount_original\":\"VERIFIED\"}',%s)",(self.prefix+'vf',self.run,self.event,self.prefix+'v',self.prefix))
   c.execute("INSERT INTO verification_sources(id,run_id,url,canonical_url,access_status,independence_group,text_hash) VALUES(%s,%s,'https://synthetic.example.test','https://synthetic.example.test','READ',%s,%s)",(self.source,self.run,self.prefix,self.prefix))
   for cid,kind,rid,field,eid in [(self.cc,'company',self.company,'identity',self.ce),(self.fc,'funding',self.event,'amount_original',self.fe)]:
    c.execute("INSERT INTO verification_claims(id,run_id,record_type,raw_record_id,field,status,decision_version) VALUES(%s,%s,%s,%s,%s,'VERIFIED',1)",(cid,self.run,kind,rid,field))
    c.execute("INSERT INTO verification_decisions(id,claim_id,version,status,reason,agent_version) VALUES(%s,%s,1,'VERIFIED','Synthetic isolated policy','synthetic-test-policy')",(cid+'d',cid))
    c.execute("INSERT INTO verification_evidence(id,run_id,claim_id,source_id,field,relation,quote,paragraph_id,query,independence_group,independent_external,evidence_hash,validity_status,validated_by,validated_at) VALUES(%s,%s,%s,%s,%s,'SUPPORTS','Synthetic isolated evidence','p1','synthetic',%s,true,%s,'ACTIVE','synthetic-test-policy',now())",(eid,self.run,cid,self.source,field,self.prefix,eid))
  for kind,rid in [('COMPANY',self.company),('FUNDING_EVENT',self.event),('LEGACY_SOURCE',self.source),('LEGACY_EVIDENCE',self.ce),('LEGACY_EVIDENCE',self.fe)]:self.state(kind,rid,'ACTIVE')
 def state(self,kind,rid,status):
  decision=uuid.uuid4().hex;review_run=uuid.uuid4().hex
  with db.connection() as c:
   c.execute("INSERT INTO corpus_quality_runs(run_id,rule_version,mode,status) VALUES(%s,'synthetic-isolated-test','APPLY','COMPLETED')",(review_run,))
   c.execute("INSERT INTO corpus_review_items(decision_id,run_id,record_type,record_id,record_sha256,quality_status,reason_code,reason) VALUES(%s,%s,%s,%s,%s,%s,'SYNTHETIC_ISOLATED','Synthetic isolated quality decision')",(decision,review_run,kind,rid,'0'*64,status))
   c.execute('INSERT INTO corpus_record_state(record_type,record_id,quality_status,decision_id,reason_code,reason) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(record_type,record_id) DO UPDATE SET quality_status=EXCLUDED.quality_status,decision_id=EXCLUDED.decision_id,reason=EXCLUDED.reason',(kind,rid,status,decision,'SYNTHETIC_ISOLATED','Synthetic isolated quality decision'))
 def rows(self):
  data=reports._snapshot();return data,next(r for r in reports._entities(data) if r['id']==self.company),next(r for r in reports._funding(data) if r['id']==self.event)
 def test_current_active_evidence_and_admitted_owner_remain_verified(self):
  _,entity,event=self.rows();self.assertEqual(entity['identity_status'],'VERIFIED');self.assertEqual(event['status'],'VERIFIED');self.assertEqual(entity['source_count'],1)
 def test_quarantined_legacy_evidence_loses_formal_membership_and_preserves_history(self):
  self.state('LEGACY_EVIDENCE',self.ce,'QUARANTINED')
  _,entity,_=self.rows();claim=entity['claims'][0]
  self.assertEqual(entity['identity_status'],'UNVERIFIED');self.assertIsNone(entity['trusted_entity']);self.assertEqual(entity['source_count'],0)
  self.assertEqual(claim['historical_status'],'VERIFIED');self.assertEqual(claim['evidence'],[]);self.assertEqual(claim['historical_evidence'][0]['validity_status'],'ACTIVE')
  self.assertEqual(claim['historical_evidence'][0]['corpus_quality']['quality_status'],'QUARANTINED')
  self.assertEqual(db.one('SELECT status FROM verification_claims WHERE id=%s',(self.cc,))['status'],'VERIFIED')
 def test_removed_source_downgrades_both_company_and_funding_fields(self):
  self.state('LEGACY_SOURCE',self.source,'REMOVED')
  _,entity,event=self.rows();self.assertEqual(entity['identity_status'],'UNVERIFIED');self.assertEqual(event['status'],'UNVERIFIED')
  self.assertEqual(event['field_statuses']['amount_original'],'UNVERIFIED');self.assertEqual(event['historical_field_statuses']['amount_original'],'VERIFIED')
  self.assertIsNone(event['last_verified_at']);self.assertEqual(event['source_count'],0)
 def test_quarantined_company_cannot_expose_trusted_identity(self):
  self.state('COMPANY',self.company,'QUARANTINED');_,entity,_=self.rows()
  self.assertEqual(entity['status'],'QUARANTINED');self.assertEqual(entity['identity_status'],'QUARANTINED');self.assertIsNone(entity['trusted_entity']);self.assertIsNone(entity['canonical_name'])
  self.assertEqual(entity['historical_status'],'VERIFIED');self.assertIsNotNone(entity['historical_trusted_entity'])
 def test_quarantined_event_is_absent_from_verified_projection(self):
  self.state('FUNDING_EVENT',self.event,'QUARANTINED');data,_,event=self.rows()
  self.assertEqual(event['status'],'QUARANTINED');self.assertIsNone(event['entity']);self.assertEqual(event['historical_status'],'VERIFIED')
  self.assertNotIn(self.event,[x['id'] for x in reports._unique_verified_funding(reports._funding(data))])
 def test_not_reviewed_source_is_not_formal_evidence(self):
  with db.connection() as c:c.execute('DELETE FROM corpus_record_state WHERE record_type=%s AND record_id=%s',('LEGACY_SOURCE',self.source))
  _,entity,event=self.rows();self.assertEqual(entity['source_count'],0);self.assertEqual(entity['identity_status'],'UNVERIFIED');self.assertEqual(event['status'],'UNVERIFIED')
 def test_external_quality_veto_is_respected(self):
  self.state('EXTERNAL_SOURCE',self.source,'QUARANTINED');_,entity,event=self.rows()
  self.assertEqual(entity['source_count'],0);self.assertEqual(event['source_count'],0)
 def test_external_evidence_quality_veto_is_respected(self):
  self.state('EXTERNAL_EVIDENCE',self.fe,'QUARANTINED');_,entity,event=self.rows()
  self.assertEqual(entity['identity_status'],'VERIFIED');self.assertEqual(event['status'],'UNVERIFIED')
 def test_projection_does_not_modify_snapshot_claim_decision_or_evidence_rows(self):
  self.state('LEGACY_EVIDENCE',self.ce,'QUARANTINED');data=reports._snapshot()
  originals={k:copy.deepcopy(data[k]) for k in reports.TABLES}
  reports._entities(data);reports._funding(data)
  self.assertEqual({k:data[k] for k in reports.TABLES},originals)
 def test_lean_projection_matches_raw_projection_statuses_and_denominators(self):
  raw=reports._snapshot();lean=reports._projection_snapshot()
  for name in reports.TABLES:self.assertEqual(len(raw[name]),len(lean[name]))
  self.assertEqual(len(raw['companies']),len(lean['companies']));self.assertEqual(len(raw['funding_events']),len(lean['funding_events']))
  for builder in (reports._entities,reports._funding):
   def signatures(data):
    return {r['id']:(r['status'],r.get('identity_status'),r['source_count'],r['historical_status'],[(c['id'],c['status'],[e['id'] for e in c['evidence']]) for c in r['claims']]) for r in builder(data)}
   self.assertEqual(signatures(raw),signatures(lean))
  self.assertTrue(all('context' not in c and c['context_deferred'] for c in lean['verification_claims']))
  self.assertTrue(all('context' in c for c in raw['verification_claims']))
 def test_single_record_detail_lazy_loads_original_raw_data_and_claim_context(self):
  original={'synthetic_preserved_source':'Original context retained for audit'}
  with db.connection() as c:
   c.execute('UPDATE companies SET data=%s WHERE id=%s',(db.Jsonb(original),self.company))
   c.execute('UPDATE funding_events SET data=%s WHERE id=%s',(db.Jsonb(original),self.event))
   c.execute('UPDATE verification_claims SET context=%s WHERE id=ANY(%s)',(db.Jsonb(original),[self.cc,self.fc]))
  lean=reports._projection_snapshot();entity=next(r for r in reports._entities(lean) if r['id']==self.company)
  self.assertTrue(entity['raw_data_deferred']);self.assertIsNone(entity['raw_data'])
  detail=reports.entity_detail(self.company);funding=reports.funding_detail(self.event)
  self.assertEqual(detail['raw_data'],original);self.assertFalse(detail['raw_data_deferred'])
  self.assertEqual(detail['claims'][0]['context'],original);self.assertFalse(detail['claims'][0]['context_deferred'])
  self.assertEqual(funding['raw_description'],original);self.assertEqual(funding['claims'][0]['context'],original)
 def make_quality_job(self,kind='quality_entity'):
  rid=self.company if kind=='quality_entity' else self.event
  cid=self.cc if kind=='quality_entity' else self.fc
  return db.enqueue(kind,{'run_id':self.run,'record_type':'company' if kind=='quality_entity' else 'funding','raw_record_id':rid,'claim_ids':[cid],'channel_id':'verification_search'},'synthetic-quality-job-'+uuid.uuid4().hex)
 def test_quarantined_job_pauses_with_checkpoint_without_network_or_channel_changes(self):
  from unittest.mock import patch
  import wi_verification as verification
  job=self.make_quality_job();self.state('COMPANY',self.company,'QUARANTINED')
  before=db.rows('SELECT channel_id,state FROM collection_channels ORDER BY channel_id')
  with patch.object(verification.net,'search',side_effect=AssertionError('No network for quarantined job')),patch.object(verification.net,'read_source',side_effect=AssertionError('No source requests')):
   result=verification.run_verification_job(job)
  self.assertEqual(result['status'],'QUARANTINED_QUALITY')
  stored=db.one('SELECT * FROM jobs WHERE id=%s',(job['id'],))
  self.assertTrue(stored['paused']);self.assertEqual(stored['status'],'blocked');self.assertEqual(stored['blocked_state'],'QUARANTINED_QUALITY')
  self.assertEqual(stored['payload'],job['payload']);self.assertEqual(stored['result']['quality_checkpoint']['remaining_claim_ids'],[self.cc])
  self.assertEqual(stored['network_attempts'],0);self.assertEqual(db.rows('SELECT channel_id,state FROM collection_channels ORDER BY channel_id'),before)
  self.assertEqual(db.one('SELECT status FROM verification_claims WHERE id=%s',(self.cc,))['status'],'VERIFIED')
 def test_worker_quality_guard_runs_before_channel_admission(self):
  from unittest.mock import patch
  import wi_worker,wi_recovery
  job=self.make_quality_job();self.state('COMPANY',self.company,'QUARANTINED')
  with patch.object(wi_recovery,'channel_guard',side_effect=AssertionError('Guard must precede channel admission')),patch.object(wi_worker.threading,'Thread'):
   wi_worker.run_job(job)
  stored=db.one('SELECT paused,blocked_state FROM jobs WHERE id=%s',(job['id'],))
  self.assertTrue(stored['paused']);self.assertEqual(stored['blocked_state'],'QUARANTINED_QUALITY')
 def test_active_healthy_job_is_not_paused_by_local_guard(self):
  import wi_verification as verification
  job=self.make_quality_job();self.assertIsNone(verification.quarantine_quality_job(job))
  self.assertFalse(db.one('SELECT paused FROM jobs WHERE id=%s',(job['id'],))['paused'])
 def test_quarantined_owner_cannot_be_redecided_or_reactivate_evidence(self):
  import wi_verification as verification
  self.state('COMPANY',self.company,'QUARANTINED')
  result=verification.decide(self.cc);self.assertEqual(result['status'],'QUARANTINED_QUALITY')
  self.assertEqual(db.one('SELECT status FROM verification_claims WHERE id=%s',(self.cc,))['status'],'VERIFIED')
  claim=db.one('SELECT * FROM verification_claims WHERE id=%s',(self.cc,))
  self.assertIsNone(verification.add_evidence(claim,{'id':self.source},{},'not sent'))
 def test_batch_pause_only_touches_existing_quarantined_tasks(self):
  import wi_verification as verification
  bad=self.make_quality_job();healthy=self.make_quality_job('quality_funding')
  self.state('COMPANY',self.company,'QUARANTINED')
  result=verification.pause_quarantined_quality_jobs()
  self.assertIn(bad['id'],result['job_ids']);self.assertNotIn(healthy['id'],result['job_ids'])
  self.assertFalse(db.one('SELECT paused FROM jobs WHERE id=%s',(healthy['id'],))['paused']);self.assertEqual(result['channels_changed'],0)
 def test_live_contexts_exclude_quarantined_old_versions_and_preserve_valid_alias_evidence(self):
  import wi_verification as verification
  article=self.prefix+'article';name='Synthetic company '+self.prefix
  with db.connection() as c:
   c.execute("INSERT INTO articles(id,identity_key,url,title,source_kind,integrity_status,analysis_allowed,content_hash,document) VALUES(%s,%s,'https://synthetic.example.test/article','Synthetic isolated','official','TEXT_COMPLETE_ASSETS_PARTIAL',true,'synthetic','{}')",(article,article))
   for suffix,version in [('good',1),('bad',1),('old',0)]:
    c.execute("INSERT INTO facts(id,article_id,article_version,track,category,entity_name,field,value,quote,paragraph_id,fact_type,verification_status,fingerprint,evidence_group,document) VALUES(%s,%s,%s,'startup','company',%s,'identity','{}',%s,'p1','reported','source_reported',%s,%s,'{}')",(self.prefix+suffix,article,version,name,'Synthetic '+suffix,self.prefix+suffix,self.prefix))
  self.state('LEGACY_FACT',self.prefix+'good','ACTIVE');self.state('LEGACY_FACT',self.prefix+'bad','QUARANTINED');self.state('LEGACY_FACT',self.prefix+'old','ACTIVE')
  self.assertEqual([r['fact_id'] for r in verification._contexts(name)],[self.prefix+'good'])
  original={'record_type':'funding','subject_name':'A legitimate alias','context':{'contexts':[{'fact_id':self.prefix+'good'},{'fact_id':self.prefix+'bad'}],'raw_fact_refs':[{'id':self.prefix+'good'},{'id':self.prefix+'bad'},{'id':self.prefix+'old'}]}}
  saved=copy.deepcopy(original);fresh=verification._refresh_live_contexts([original])[0]
  self.assertEqual([r['id'] for r in fresh['context']['raw_fact_refs']],[self.prefix+'good']);self.assertEqual(original,saved)
  self.state('ARTICLE',article,'QUARANTINED');self.assertEqual(verification._contexts(name),[])
 def test_not_reviewed_job_is_persistently_held_for_quality_review(self):
  from unittest.mock import patch
  import wi_verification as verification
  job=self.make_quality_job()
  with db.connection() as c:c.execute('DELETE FROM corpus_record_state WHERE record_type=%s AND record_id=%s',('COMPANY',self.company))
  with patch.object(verification.net,'search',side_effect=AssertionError('No network before quality review')):
   result=verification.run_verification_job(job)
  self.assertEqual(result['status'],'QUALITY_REVIEW_REQUIRED')
  stored=db.one('SELECT paused,blocked_state,payload FROM jobs WHERE id=%s',(job['id'],))
  self.assertTrue(stored['paused']);self.assertEqual(stored['blocked_state'],'QUALITY_REVIEW_REQUIRED');self.assertEqual(stored['payload'],job['payload'])

if __name__=='__main__':unittest.main()
