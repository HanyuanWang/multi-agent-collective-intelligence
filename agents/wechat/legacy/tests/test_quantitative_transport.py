"""Native proof and frozen queue guards; all fabricated traffic remains in isolated PG schema."""
import sys,json,uuid,unittest,hashlib
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_channels as channels
import wi_industry_store as store
import wi_research_quality as quality
import wi_quantitative_transport as transport

class QuantitativeTransportPGTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.previous=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=cls.schema;db.migrate();channels.ensure_channels()
  cls.out=ROOT/'acceptance/quantitative-all-5138-20261106/tests'/cls.schema;cls.out.mkdir(parents=True)
 @classmethod
 def tearDownClass(cls):
  from psycopg import sql
  with db.connection() as c:c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
  db.SCHEMA=cls.previous
 def fixture(self):
  slug=uuid.uuid4().hex;url='https://synthetic.example.test/'+slug
  text='Company Synthetic '+slug+' reported annual AI revenue of 100 million dollars in 2025, on a consolidated reporting basis.'
  body=('<html><head><title>Synthetic isolated revenue test</title></head><body><main><p>'+text+'</p></main></body></html>').encode()
  path=ROOT/'runtime/public-responses'/(transport.sha(body)+'.html');path.parent.mkdir(exist_ok=True);path.write_bytes(body)
  doc={'url':url,'title':'Synthetic isolated AI revenue source','publisher':'Synthetic Fixture','source_kind':'official','analysis_allowed':True,'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL','collected_at':'2025-07-01T00:00:00+00:00','paragraphs':[{'id':'p1','text':text}],'markdown':text,'metadata':{'provider':'public_url','http_status':200,'content_type':'text/html; charset=utf-8','content_storage_allowed':True,'public_response_path':str(path),'response_sha256':transport.sha(body),'public_response_archive_scope':'public_html_without_session_credentials; not_fulltext_success'}}
  a=db.save_article(doc)
  with db.connection() as c:d=store.index_item(store._article_input(a,{'text_complete':True,'quality_level':3}),c)
  o=db.one("SELECT * FROM research_observations WHERE document_id=%s AND data ? 'raw_value' ORDER BY id LIMIT 1",(d['id'],));rid=quality.ensure_claim(o['id'])
  q=db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,));n=db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,))
  snap={**q,'value':n['value'],'article_version':a['version']};run='synthetic-qv-'+slug
  cohort={'cohort_id':run,'total':1,'ids_sha256':transport.sha(rid),'items':[snap]};f=self.out/(slug+'.json');f.write_text(transport.json_text(cohort),'utf-8')
  transport.seed_cohort(f);task=transport.claim_task(run)
  return {'article':a,'doc':d,'obs':o,'rid':rid,'run':run,'cohort':f,'task':task,'body':body,'path':path,'text':text,'url':url,'snap':json.loads(transport.json_text(snap))}
 def fake_http(self,fixture):
  def fetch(url,*,admission_check=None,**kw):
   self.assertTrue(kw['respect_robots']);admission_check(url)
   return {'url':url,'body':fixture['body'],'text':fixture['body'].decode(),'content_type':'text/html; charset=utf-8','status_code':200,'headers':{'content-type':'text/html','set-cookie':'SENSITIVE_SHOULD_NOT_STORE'},'transport_kind':'validated_public_http'}
  return fetch
 def archive_source(self,f):
  result=transport.capture_archive(f['task'],f['article']['id'],f['article']['version']);self.assertEqual(result['state'],'READ')
  source=transport.source_for_packet(result['receipt_id'],'official_financial');e={'quote':f['text'],'relation':'SUPPORTS','reason':'Isolated test original exact disclosure'}
  return result,source,e
 def test_arbitrary_self_reported_json200_rejected(self):
  with self.assertRaisesRegex(ValueError,'app-owned'):transport.validate_native_source({'method':'runtime_http','url':'https://fake.example.test/','http_status':200,'access_status':'READ'},{'quote':'pretend'})
 def test_archive_zero_requests_and_original_date(self):
  f=self.fixture()
  with patch.object(transport.channels,'consume_request',side_effect=AssertionError('archive must not consume')),patch.object(transport.net,'inherited_hold',side_effect=AssertionError('cached legal bytes are allowed')):
   result,source,e=self.archive_source(f);proof=transport.validate_native_source(source,e)
  self.assertFalse(proof['request_sent']);self.assertEqual(result['network_requests'],0);self.assertIn('2025-07-01',source['fetched_at'])
  self.assertEqual(db.one('SELECT count(*) n FROM qv_items WHERE run_id=%s',(f['run'],))['n'],1)
 def test_archive_current_date_not_accepted(self):
  f=self.fixture();r,s,e=self.archive_source(f);s['fetched_at']='2026-11-06T00:00:00+00:00'
  with self.assertRaisesRegex(ValueError,'original actual read date'):transport.validate_native_source(s,e)
 def test_archive_original_body_tamper_rejected(self):
  f=self.fixture();r,s,e=self.archive_source(f);old=f['path'].read_bytes()
  try:
   f['path'].write_bytes(old+b'changed')
   with self.assertRaisesRegex(ValueError,'SHA256'):transport.validate_native_source(s,e)
  finally:f['path'].write_bytes(old)
 def test_preexisting_auth_hold_is_persisted_without_consuming_or_fetching(self):
  f=self.fixture();e=channels.ChannelBlocked('verification_reads','AUTH_REQUIRED','Known source still needs authorized access',host='synthetic.example.test',admission_blocked=True)
  with patch.object(transport,'_host_check',side_effect=e),patch.object(transport.channels,'consume_request',side_effect=AssertionError('do not consume')),patch.object(transport.acquisition,'fetch_public',side_effect=AssertionError('do not request')):r=transport.capture_http(f['task'])
  self.assertEqual(r['state'],'BLOCKED');self.assertFalse(r['request_sent'])
  receipt=db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(r['receipt_id'],));self.assertFalse(receipt['request_sent']);self.assertFalse(receipt['admission']['admitted']);self.assertIsNone(receipt['http_status'])
  task=db.one('SELECT * FROM qv_source_tasks WHERE task_id=%s',(f['task']['task_id'],));self.assertEqual(task['status'],'ACCESS_BLOCKED');self.assertEqual(task['blocked_state'],'AUTH_REQUIRED');self.assertIsNone(task['lease_until']);self.assertIsNone(task['worker_token']);self.assertEqual(task['attempts'],1)
 def test_native_url_binding(self):
  f=self.fixture();r,s,e=self.archive_source(f);s['url']='https://different.example.test/other'
  with self.assertRaisesRegex(ValueError,'captured final URL'):transport.validate_native_source(s,e)
 def test_persisted_rq_source_shape_resolves_actual_receipt(self):
  f=self.fixture();r,s,e=self.archive_source(f)
  persisted={k:v for k,v in s.items() if k not in ('receipt_id','capture_mode')}
  proof=transport.validate_native_source(persisted,e);self.assertEqual(proof['receipt_id'],r['receipt_id'])
  persisted['receipt_id']='wrong-explicit-receipt'
  with self.assertRaisesRegex(ValueError,'app-owned'):transport.validate_native_source(persisted,e)
 def test_full_text_cannot_be_substituted(self):
  f=self.fixture();r,s,e=self.archive_source(f);s['text']='Pretend revenue of 999 billion.'
  with self.assertRaisesRegex(ValueError,'full actually read'):transport.validate_native_source(s,e)
 def test_envelope_path_cannot_be_substituted(self):
  f=self.fixture();r,s,e=self.archive_source(f);s['raw_path']=str(self.out/'pretend.json')
  with self.assertRaisesRegex(ValueError,'capture root'):transport.validate_native_source(s,e)
 def test_http_actual_event_and_bytes_required(self):
  f=self.fixture()
  with patch.object(transport.acquisition,'fetch_public',self.fake_http(f)):
   r=transport.capture_http(f['task'])
  self.assertEqual(r['state'],'READ');s=transport.source_for_packet(r['receipt_id'],'official_financial');e={'quote':f['text']}
  proof=transport.validate_native_source(s,e);self.assertTrue(proof['request_sent'])
  envelope=Path(s['raw_path']).read_text('utf-8');self.assertNotIn('SENSITIVE_SHOULD_NOT_STORE',envelope)
  with db.connection() as c:c.execute("UPDATE channel_events SET evidence=evidence-'qv_receipt_id' WHERE id=(SELECT channel_event_id FROM qv_http_receipts WHERE receipt_id=%s)",(r['receipt_id'],))
  with self.assertRaisesRegex(ValueError,'channel event'):transport.validate_native_source(s,e)
 def test_parse_failure_preserves_actual_public_response_diagnostics(self):
  f=self.fixture();actual=b'<html><main>Too short</main></html>'
  def fetch(url,*,admission_check=None,**kw):
   admission_check(url)
   return {'url':url,'body':actual,'content_type':'text/html','status_code':200,'headers':{'set-cookie':'DO_NOT_PERSIST'},'transport_kind':'validated_public_http'}
  with patch.object(transport.acquisition,'fetch_public',fetch):r=transport.capture_http(f['task'])
  self.assertEqual(r['state'],'READ_FAILED')
  row=db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(r['receipt_id'],))
  self.assertEqual(row['http_status'],200);self.assertEqual(row['response_type'],'text/html');self.assertTrue(row['request_sent'])
  self.assertEqual(Path(row['body_path']).read_bytes(),actual);self.assertEqual(row['body_sha256'],transport.sha(actual))
  diag=Path(row['body_path']).with_name('actual-response-diagnostics.json').read_text('utf-8')
  self.assertNotIn('DO_NOT_PERSIST',diag);self.assertFalse(json.loads(diag)['fact_verified']);self.assertFalse(json.loads(diag)['parsed_successfully'])
  with self.assertRaisesRegex(ValueError,'no completed actual source'):transport.source_for_packet(r['receipt_id'])
  self.assertNotEqual(db.one('SELECT status FROM qv_source_tasks WHERE task_id=%s',(f['task']['task_id'],))['status'],'READ_PENDING_REVIEW')
 def test_credential_response_never_saved_on_parse_failure(self):
  f=self.fixture();actual=b'<html><main>X-Amz-Credential=DO_NOT_PERSIST</main></html>'
  def fetch(url,*,admission_check=None,**kw):
   admission_check(url)
   return {'url':url,'body':actual,'content_type':'text/html','status_code':200,'headers':{},'transport_kind':'validated_public_http'}
  with patch.object(transport.acquisition,'fetch_public',fetch):r=transport.capture_http(f['task'])
  row=db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(r['receipt_id'],))
  self.assertEqual(r['state'],'READ_FAILED');self.assertIsNone(row['body_path'])
  self.assertFalse((transport.RAW_ROOT/f['run']/r['receipt_id']/'response.body').exists())
 def test_capture_requires_finite_live_lease(self):
  f=self.fixture();old=dict(f['task']);old['worker_token']='wrong'
  with patch.object(transport.acquisition,'fetch_public',side_effect=AssertionError('must not fetch')):
   with self.assertRaisesRegex(ValueError,'finite source-task lease'):transport.capture_archive(old,f['article']['id'],f['article']['version'])
 def test_frozen_denominator_cannot_be_overwritten(self):
  f=self.fixture();old=transport.progress(f['run']);transport.seed_cohort(f['cohort']);self.assertEqual(transport.progress(f['run'])['frozen_count'],old['frozen_count'])
  data=json.loads(f['cohort'].read_text('utf-8'));data['extra']='changed';f['cohort'].write_text(json.dumps(data),'utf-8')
  with self.assertRaisesRegex(ValueError,'cannot overwrite'):transport.seed_cohort(f['cohort'])
 def test_rate_pause_can_resume_only_at_explicit_authorized_time(self):
  f=self.fixture();past=transport.now()-transport.timedelta(seconds=1)
  with db.connection() as c:c.execute("UPDATE qv_source_tasks SET status='ACCESS_BLOCKED',blocked_state='RATE_LIMITED',available_at=%s,checkpoint=%s,worker_token=NULL,lease_until=NULL WHERE task_id=%s",(past,db.Jsonb({'retry_at_authorized':past.isoformat()}),f['task']['task_id']))
  task=transport.claim_task(f['run'],f['task']['task_id']);self.assertIsNotNone(task);self.assertEqual(task['attempts'],2)
  with db.connection() as c:c.execute("UPDATE qv_source_tasks SET status='ACCESS_BLOCKED',blocked_state='RATE_LIMITED',worker_token=NULL,lease_until=NULL WHERE task_id=%s",(f['task']['task_id'],))
  self.assertIsNone(transport.claim_task(f['run'],f['task']['task_id']))
 def test_auth_and_unknown_rate_pauses_do_not_resume_by_time_alone(self):
  for state,checkpoint in [('AUTH_REQUIRED',{'retry_at_authorized':'2000-01-01T00:00:00+00:00'}),('QUOTA_EXHAUSTED',{'retry_at_authorized':'2000-01-01T00:00:00+00:00'}),('RATE_LIMITED',{})]:
   f=self.fixture()
   with db.connection() as c:c.execute("UPDATE qv_source_tasks SET status='ACCESS_BLOCKED',blocked_state=%s,available_at=now()-interval '1 second',checkpoint=%s,worker_token=NULL,lease_until=NULL WHERE task_id=%s",(state,db.Jsonb(checkpoint),f['task']['task_id']))
   self.assertIsNone(transport.claim_task(f['run'],f['task']['task_id']))
 def test_future_authorized_rate_time_is_not_early_retried(self):
  f=self.fixture();future=transport.now()+transport.timedelta(minutes=15)
  with db.connection() as c:c.execute("UPDATE qv_source_tasks SET status='ACCESS_BLOCKED',blocked_state='RATE_LIMITED',available_at=%s,checkpoint=%s,worker_token=NULL,lease_until=NULL WHERE task_id=%s",(future,db.Jsonb({'retry_at_authorized':future.isoformat()}),f['task']['task_id']))
  self.assertIsNone(transport.claim_task(f['run'],f['task']['task_id']))
 def test_task_read_never_marks_fact_verified(self):
  f=self.fixture();self.archive_source(f);p=transport.progress(f['run'])
  self.assertEqual(p['actual_new_review_cases'],[]);self.assertEqual(p['items'],[{'status':'SOURCE_READ_PENDING_REVIEW','records':1}])
 def test_local_arithmetic_cannot_relabel_the_actual_case_outcome(self):
  f=self.fixture();result,source,e=self.archive_source(f)
  case={'observation_id':f['obs']['id'],'cohort':'commercialization','outcome':'UNVERIFIED','conclusion':'Synthetic isolated unknown actual source truth; no external fact confirmation','external_evidence':[{'source':source,'quote':f['text'],'relation':'CONTEXT','reason':'Synthetic actual archive field context only'}]}
  packet=self.out/(uuid.uuid4().hex+'-packet.json');packet.write_text(json.dumps({'schema_version':quality.VERSION,'cases':[case]}),'utf-8');cid=quality.import_packet(packet)['case_ids'][0];transport.mark_case_reviewed(f['run'],f['rid'],cid)
  with db.connection() as c:c.execute("UPDATE qv_items SET status='REVIEWED_CALCULATION',reviewed_outcome='CALCULATION_REPRODUCED' WHERE run_id=%s",(f['run'],))
  p=transport.progress(f['run']);self.assertEqual(p['actual_new_review_cases'],[{'reviewed_outcome':'UNVERIFIED','records':1}]);self.assertEqual(p['current_review_outcomes'],[{'reviewed_outcome':'CALCULATION_REPRODUCED','records':1}]);self.assertEqual(p['remaining']['unresolved'],1);self.assertEqual(p['reviewed_unique_records'],1)
 def test_case_sync_never_reverts_latest_to_older_case(self):
  f=self.fixture();result,source,e=self.archive_source(f)
  ids=[]
  for step in (1,2):
   case={'observation_id':f['obs']['id'],'cohort':'commercialization','outcome':'PRIMARY_DISCLOSURE_CONFIRMED','conclusion':'Synthetic isolated actual source comparison version '+str(step),'comparison':{'scope_compatible':True,'reason':'Same isolated stated annual financial period and consolidated entity'},'external_evidence':[{'source':source,'quote':f['text'],'relation':'SUPPORTS','location':'p1','reason':'Synthetic exact original published input, not independent corroboration'}]}
   packet=self.out/(uuid.uuid4().hex+'-packet.json');packet.write_text(json.dumps({'schema_version':quality.VERSION,'cases':[case]},ensure_ascii=False),'utf-8');ids.append(quality.import_packet(packet)['case_ids'][0])
  transport.mark_case_reviewed(f['run'],f['rid'],ids[-1])
  self.assertEqual(transport.sync_case_reviews(f['run'])['new_actual_case_links'],0)
  self.assertEqual(db.one('SELECT case_id FROM qv_items WHERE run_id=%s AND research_id=%s',(f['run'],f['rid']))['case_id'],ids[-1])
 def test_external_source_registration_preserves_frozen_ids(self):
  f=self.fixture();before=transport.progress(f['run'])['frozen_count']
  result=transport.ensure_source_task(f['run'],'https://actual-primary.example.test/report',[f['rid']])
  self.assertEqual(result['linked_frozen_claims'],1);self.assertFalse(result['claim_denominator_changed'])
  self.assertEqual(transport.progress(f['run'])['frozen_count'],before)
  with self.assertRaisesRegex(ValueError,'exact frozen cohort'):transport.ensure_source_task(f['run'],'https://actual-primary.example.test/report',['not-in-cohort'])
 def test_changed_task_url_cannot_consume_or_fetch(self):
  f=self.fixture();fake={**f['task'],'url':'https://different.example.test/fake'}
  with patch.object(transport.channels,'consume_request',side_effect=AssertionError('must not reserve')):
   with self.assertRaisesRegex(ValueError,'finite source-task lease'):transport.capture_http(fake)
 def test_manual_self_reported_public_metadata_not_archived_proof(self):
  f=self.fixture()
  with db.connection() as c:c.execute("UPDATE article_versions SET document=jsonb_set(document,'{source_kind}','\"manual\"'::jsonb) WHERE article_id=%s AND version=%s",(f['article']['id'],f['article']['version']))
  with self.assertRaisesRegex(ValueError,'Manual/user-provided'):transport.capture_archive(f['task'],f['article']['id'],f['article']['version'])
 def test_credentials_never_admitted(self):
  for url in ['https://example.com/?token=PRIVATE','https://example.com/?X-Amz-Security-Token=PRIVATE','https://a:b@example.com/']:
   with self.assertRaises(ValueError):transport.canonical(url)
 def test_platform_auth_hold_is_not_borrowed_channel(self):
  with db.connection() as c:c.execute("UPDATE collection_channels SET state='AUTH_REQUIRED' WHERE channel_id='weread'")
  with self.assertRaises(channels.ChannelBlocked):transport._host_check('https://weread.qq.com/web/reader/public')
 def test_local_review_requires_exact_full_context(self):
  f=self.fixture();r=f['snap'];reason='This isolated source numeric expression is an explicit tool configuration parameter, not an observed financial metric.'
  data={'run_id':f['run'],'research_id':f['rid'],'decision':'NON_FACTUAL_MEASUREMENT','reason':reason,'original_value':r['value'],'corrected_value':None,'original_evidence':r['original_evidence'],'full_context':f['text'],'evidence_location':r['evidence_location']}
  path=self.out/(uuid.uuid4().hex+'-review.json');path.write_text(json.dumps(data),'utf-8')
  result=transport.record_local_review(f['run'],f['rid'],data['decision'],reason,path)
  self.assertFalse(result['external_fact_confirmed']);self.assertFalse(result['formal_evidence_withdrawn'])
  self.assertEqual(db.one('SELECT value FROM rq_quantities WHERE research_id=%s',(f['rid'],))['value'],r['value'])
  data['full_context']='Fabricated context';path2=self.out/(uuid.uuid4().hex+'-review.json');path2.write_text(json.dumps(data),'utf-8')
  with self.assertRaisesRegex(ValueError,'full paragraph'):transport.record_local_review(f['run'],f['rid'],data['decision'],reason,path2)

class CalculationReviewTests(unittest.TestCase):
 def fixture(self):
  context='The author uses revenue 104 and costs 50 in the same reported monetary unit and computes a revenue-to-cost ratio of 2.08.'
  review={'original_value':'2.08','full_context':context}
  document={'paragraphs':[{'id':'p1','text':context}]}
  calc={'formula':'104 / 50','operation':'ratio','inputs':[{'literal':'104','source_quote':context},{'literal':'50','source_quote':context}],'result':'2.08','rounding_places':2,'units_compatible':True,'unit_basis':'Both author inputs have the same reported monetary unit; arithmetic reproduction does not confirm the assumptions.'}
  return calc,review,document
 def test_ratio_reproduced_is_not_primary_or_independent(self):
  calc,review,document=self.fixture();result=transport.validate_calculation(calc,review,document)
  self.assertFalse(result['verified_input_values']);self.assertFalse(result['independently_verified'])
 def test_wrong_arithmetic_not_accepted(self):
  calc,review,document=self.fixture();calc['result']='2.09'
  with self.assertRaisesRegex(ValueError,'does not reproduce'):transport.validate_calculation(calc,review,document)
 def test_input_without_actual_quote_not_accepted(self):
  calc,review,document=self.fixture();calc['inputs'][0]['literal']='999'
  with self.assertRaisesRegex(ValueError,'not literally present'):transport.validate_calculation(calc,review,document)
 def test_arbitrary_formula_code_cannot_execute(self):
  calc,review,document=self.fixture();calc['operation']='eval'
  with self.assertRaisesRegex(ValueError,'no eval'):transport.validate_calculation(calc,review,document)

class RedirectAdmissionTests(unittest.TestCase):
 def run_hops(self,robots_redirect):
  acq=transport.acquisition;requests=[];checks=[]
  start='https://initial.example.test/article';held='https://held.example.test/blocked'
  class Response:
   def __init__(self,url):
    self.status_code=301 if robots_redirect or not url.endswith('/robots.txt') else 200
    self.headers={'location':held,'content-type':'text/plain'}
   def __enter__(self):return self
   def __exit__(self,*args):pass
   def iter_bytes(self):yield b'User-agent: *\nAllow: /\n'
   def raise_for_status(self):pass
  class Client:
   def __init__(self,**kwargs):pass
   def __enter__(self):return self
   def __exit__(self,*args):pass
   def stream(self,method,url,**kwargs):requests.append(url);return Response(url)
  def guard(url):
   checks.append(url)
   if url==held:raise channels.ChannelBlocked('verification_reads','AUTH_REQUIRED','Synthetic held destination',host='held.example.test',admission_blocked=True)
  with patch.object(acq,'safe_url',side_effect=acq.canonical_url),patch.object(acq,'_pinned_target',side_effect=lambda url:(url,url,'initial.example.test','initial.example.test')),patch.object(acq,'_public_request_slot',side_effect=lambda *a,**k:nullcontext()),patch.object(acq.httpx,'Client',Client),patch.object(acq,'_read_robots_policy_cache',return_value=None),patch.object(acq,'_save_robots_policy_cache',return_value=None),patch.dict(acq._ROBOTS,{},clear=True):
   with self.assertRaises(channels.ChannelBlocked):acq.fetch_public(start,respect_robots=True,admission_check=guard)
  self.assertIn(held,checks);self.assertNotIn(held,requests)
  self.assertEqual(len(requests),1 if robots_redirect else 2)
 def test_robots_redirect_checked_before_held_host_request(self):self.run_hops(True)
 def test_article_redirect_checked_before_held_host_request(self):self.run_hops(False)

if __name__=='__main__':unittest.main()