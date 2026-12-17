"""Bounded queue transitions in isolated PG schemas; no production/network fixtures."""
import copy,json,sys,unittest,uuid
from contextvars import Context
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_channels as channels
import wi_body_batch as batch
import wi_worker as worker
from tests import test_research_quality as base

class BodyAdmissionTests(unittest.TestCase):
 def setUp(self):
  self.now=datetime.now(timezone.utc)
  self.snapshot={'moment':self.now,'channels':{'article_body':{'state':'READY','daily_limit':10}},'holds':[],'counters':{}}
  self.job={'kind':'acquire','attempts':0,'max_attempts':3,'payload':{'url':'https://original.example.test/story','source_kind':'public_media','channel_id':'article_body','store_content':True}}
 def test_expired_rate_holds_are_not_probed(self):
  self.snapshot['holds']=[{'channel_id':'verification_reads','host':'www.original.example.test','state':'RATE_LIMITED','retry_at':self.now-timedelta(days=1)}]
  before=copy.deepcopy(self.snapshot)
  self.assertEqual(batch.admission(self.job,self.snapshot),'HOST_RATE_LIMITED');self.assertEqual(self.snapshot,before)
 def test_attempt_retry_quota_and_auth_guards(self):
  self.job['attempts']=3;self.assertEqual(batch.admission(self.job,self.snapshot),'MAX_ATTEMPTS');self.job['attempts']=0
  self.job['resume_after']=self.now+timedelta(hours=1);self.assertEqual(batch.admission(self.job,self.snapshot),'RETRY_AT_NOT_DUE');self.job.pop('resume_after')
  self.snapshot['counters']['article_body']={'used':10};self.assertEqual(batch.admission(self.job,self.snapshot),'LOCAL_QUOTA_EXHAUSTED');self.snapshot['counters']={}
  self.snapshot['channels']['article_body']['state']='AUTH_REQUIRED';self.assertEqual(batch.admission(self.job,self.snapshot),'CHANNEL_AUTH_REQUIRED')
 def test_wechat_and_directories_stay_out(self):
  self.job['payload']['url']='https://mp.weixin.qq.com/s/real-syntax-only';self.assertEqual(batch.admission(self.job,self.snapshot),'WECHAT_CHANNEL_PAUSED')
  self.job['payload']['url']='https://original.example.test/blog/';self.assertEqual(batch.admission(self.job,self.snapshot),'DIRECTORY_URL_NOT_ARTICLE')
 def test_robots_responses_never_count_as_article_requests(self):
  observations=[{'http_status':403,'actual_request_sent':True,'evidence':{'failure_stage':'robots_check'}},
    {'http_status':200,'actual_request_sent':True,'evidence':{}},
    {'http_status':None,'actual_request_sent':None,'evidence':{'failure_stage':'article_request'}},
    {'http_status':None,'actual_request_sent':None,'evidence':{'failure_stage':'robots_check'}}]
  counts=batch.transport_counts(observations)
  self.assertEqual(counts['http_responses_received'],2);self.assertEqual(counts['confirmed_article_requests'],1)
  self.assertEqual(counts['robots_http_responses_received'],1);self.assertEqual(counts['unknown_article_request_outcomes'],1)
  self.assertEqual(counts['robots_checks_without_response'],1)
 def test_priority_is_a_candidate_hint_not_verified_fact(self):
  self.job['payload']['title']='AI模型性能Benchmark 研究';level,reason=batch.priority(self.job)
  self.assertEqual(level,'P0');self.assertIn('not a verified',reason)

class BodyBatchPGTests(unittest.TestCase):
 setUpClass=classmethod(base.ResearchQualityPGTests.setUpClass.__func__)
 tearDownClass=classmethod(base.ResearchQualityPGTests.tearDownClass.__func__)
 def setUp(self):
  self.assertTrue(db.SCHEMA.startswith('wi_test_'))
  with db.connection() as c:
   for channel in ('article_body','official_articles','verification_reads'):
    c.execute("INSERT INTO collection_channels(channel_id,display_name,state,daily_limit,authorization_kind,quota_origin) VALUES(%s,'synthetic','READY',100,'public','LOCAL_POLICY') ON CONFLICT(channel_id) DO UPDATE SET state='READY',daily_limit=100",(channel,))
 def job(self,url=None,title='AI技术研究报告',**changes):
  url=url or 'https://synthetic.example.test/articles/'+uuid.uuid4().hex
  j=db.enqueue('acquire',{'url':url,'source_kind':'official','channel_id':'article_body','store_content':True,'title':title},db.uid())
  if changes:
   with db.connection() as c:
    for name,value in changes.items():
     self.assertIn(name,('paused','attempts','max_attempts','available_at','resume_after','status','lease_until'))
     c.execute('UPDATE jobs SET '+name+'=%s WHERE id=%s',(value,j['id']))
  return db.one('SELECT * FROM jobs WHERE id=%s',(j['id'],))
 def article(self,url,*,permission=True,reportage=True):
  text=('Company announced its AI research results today. ' if reportage else 'Try for free. Get started. Pricing plans. ')*10+url
  return db.save_article({'url':url,'title':'Synthetic AI research disclosure','source_kind':'official','analysis_allowed':True,
    'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL','markdown':text,'paragraphs':[{'id':'p1','text':text}],
    'metadata':{'content_storage_allowed':permission,'http_status':200,'provider':'public_url'}})
 def manifest(self,job):
  m={'schema_version':batch.VERSION,'database_schema':db.SCHEMA,'batch_id':db.uid(),'max_jobs':1,
     'jobs':[{'job_id':job['id'],'url':job['payload']['url'],'host':'synthetic.example.test'}],'receipts':[]}
  p=self.out/(db.uid()+'-body-batch.json');batch._dump(p,m);return p
 def test_plan_readonly_deduplicates_and_prioritizes(self):
  p0=self.job(title='AI行业市场规模研究');duplicate=self.job(p0['payload']['url'],title='AI行业市场规模研究')
  blocked=self.job(paused=True);exhausted=self.job(attempts=3)
  before=db.rows('SELECT id,status,attempts,payload FROM jobs ORDER BY id')
  with patch('wi_acquisition.fetch_public',side_effect=AssertionError('no network')):
   result=batch.plan(50)
  self.assertEqual(db.rows('SELECT id,status,attempts,payload FROM jobs ORDER BY id'),before)
  ids={x['job_id'] for x in result['jobs']};self.assertIn(p0['id'],ids);self.assertNotIn(duplicate['id'],ids)
  self.assertNotIn(blocked['id'],ids);self.assertNotIn(exhausted['id'],ids)
  self.assertEqual(next(x for x in result['jobs'] if x['job_id']==p0['id'])['priority'],'P0')
 def test_claim_recovers_only_manifest_lease_and_never_exhausted(self):
  expired=datetime.now(timezone.utc)-timedelta(minutes=10)
  one=self.job(status='running',lease_until=expired);other=self.job(status='running',lease_until=expired)
  claimed,reason=batch.claim_one(one['id']);self.assertFalse(reason);self.assertEqual(claimed['attempts'],1)
  self.assertEqual(db.one('SELECT lease_until FROM jobs WHERE id=%s',(other['id'],))['lease_until'],expired)
  capped=self.job(attempts=3);before=db.one('SELECT * FROM jobs WHERE id=%s',(capped['id'],))
  self.assertEqual(batch.claim_one(capped['id']),(None,'MAX_ATTEMPTS'));self.assertEqual(db.one('SELECT * FROM jobs WHERE id=%s',(capped['id'],)),before)
 def test_complete_reuse_requires_permission_role_current_hash(self):
  j=self.job();a=self.article(j['payload']['url']);result=batch.reusable_receipt(j)
  self.assertTrue(result['existing_article_reused']);self.assertFalse(result['new_complete_body'])
  j2=self.job();self.article(j2['payload']['url'],permission=False);self.assertIsNone(batch.reusable_receipt(j2))
  j3=self.job();self.article(j3['payload']['url'],reportage=False);self.assertIsNone(batch.reusable_receipt(j3))
  with db.connection() as c:c.execute("UPDATE articles SET content_hash='mismatch' WHERE id=%s",(a['id'],))
  self.assertIsNone(batch.reusable_receipt(j))
 def test_local_reuse_executes_real_job_without_request_and_replay_is_idempotent(self):
  j=self.job();article=self.article(j['payload']['url']);p=self.manifest(j)
  with patch('wi_acquisition.acquire_url',side_effect=AssertionError('no network')),patch('wi_runtime.consume_public_request',side_effect=AssertionError('no quota')):
   result=batch.execute(p,max_seconds=30,min_host_seconds=5)
   again=batch.execute(p,max_seconds=30,min_host_seconds=5)
  after=db.one('SELECT * FROM jobs WHERE id=%s',(j['id'],))
  self.assertEqual(after['status'],'completed');self.assertEqual(after['payload'],j['payload']);self.assertEqual(after['network_attempts'],0)
  self.assertEqual(result['totals']['existing_complete_body_reused'],1);self.assertEqual(result['totals']['new_stored_complete_body'],0)
  self.assertEqual(result['totals'],again['totals']);self.assertEqual(after['attempts'],1)
  self.assertEqual(db.one('SELECT version,content_hash FROM articles WHERE id=%s',(article['id'],)),{'version':article['version'],'content_hash':article['content_hash']})
 def test_existing_complete_but_unproved_role_is_deferred_without_fetch(self):
  j=self.job();self.article(j['payload']['url'],reportage=False);p=self.manifest(j)
  before=db.one('SELECT status,attempts FROM jobs WHERE id=%s',(j['id'],))
  with patch.object(worker,'run_job',side_effect=AssertionError('must not fetch existing uncertain body')):
   batch.execute(p,max_seconds=30,min_host_seconds=5)
  self.assertEqual(db.one('SELECT status,attempts FROM jobs WHERE id=%s',(j['id'],)),before)
  saved=json.loads(p.read_text(encoding='utf-8'));self.assertEqual(saved['receipts'][0]['reason'],'EXISTING_BODY_NEEDS_ROLE_OR_PERMISSION_REVIEW')
 def test_shared_url_lock_rejects_cross_connection_and_refunds_local_claim(self):
  from wi_acquisition_lock import public_body_lock,AcquisitionBusy
  j=self.job();claimed,reason=batch.claim_one(j['id']);self.assertFalse(reason)
  with public_body_lock(j['payload']['url']):
   def another_context():
    with public_body_lock(j['payload']['url']+'?utm_source=alias'):pass
   with self.assertRaises(AcquisitionBusy):Context().run(another_context)
   with public_body_lock(j['payload']['url']+'/different'):pass
   with patch('wi_acquisition.acquire_url',side_effect=AssertionError('lock prevents network')):
    Context().run(worker.run_job,claimed)
  after=db.one('SELECT status,attempts,network_attempts FROM jobs WHERE id=%s',(j['id'],))
  self.assertEqual(after,{'status':'retry_wait','attempts':0,'network_attempts':0})
  self.assertEqual(db.one("SELECT state FROM collection_channels WHERE channel_id='article_body'")['state'],'READY')
  with public_body_lock(j['payload']['url']):pass
 def test_matching_manual_role_review_enables_only_exact_current_version(self):
  import wi_article_quality as quality
  j=self.job();a=self.article(j['payload']['url'],reportage=False)
  self.assertFalse(batch.strict_complete(a))
  review={'article_eligible':True,'kind':'ARTICLE','reason':'isolated exact source-backed manual review',
       'evidence_quotes':[a['document']['markdown']],'reviewer_version':quality.eligibility_policy_version()}
  with db.connection() as c:quality._insert_eligibility(c,a,review)
  self.assertTrue(batch.strict_complete(a))
  self.assertFalse(batch.strict_complete({**a,'version':a['version']+1}))
 def test_followup_indexes_only_this_batch_exact_complete_body(self):
  j=self.job();a=self.article(j['payload']['url']);p=self.manifest(j)
  index=db.enqueue('research_index',{'article_id':a['id'],'version':a['version'],'channel_id':'local_processing'},db.uid())
  unrelated=self.job();other=self.article(unrelated['payload']['url'])
  other_index=db.enqueue('research_index',{'article_id':other['id'],'version':other['version'],'channel_id':'local_processing'},db.uid())
  m=json.loads(p.read_text(encoding='utf-8'));m['mode']='BATCH_FINISHED';m['receipts']=[{'job_id':j['id'],'article_id':a['id'],'article_version':a['version'],'content_hash':a['content_hash'],'new_stored_complete_body':True}];batch._dump(p,m)
  with patch('wi_acquisition.fetch_public',side_effect=AssertionError('index is local')),patch.object(worker,'schedule',side_effect=AssertionError('no global scheduler')):
   result=batch.follow_up_manifest(p,max_seconds=30)
   repeated=batch.follow_up_manifest(p,max_seconds=30)
  self.assertEqual(result['attempted_local_jobs'],1);self.assertEqual(result['pending'],0)
  self.assertEqual(repeated['attempted_local_jobs'],0)
  self.assertEqual(db.one('SELECT status FROM jobs WHERE id=%s',(index['id'],))['status'],'completed')
  self.assertEqual(db.one('SELECT status FROM jobs WHERE id=%s',(other_index['id'],))['status'],'queued')
 def test_followup_refuses_source_hash_change_and_partial_body(self):
  j=self.job();a=self.article(j['payload']['url']);p=self.manifest(j)
  index=db.enqueue('research_index',{'article_id':a['id'],'version':a['version'],'channel_id':'local_processing'},db.uid())
  m=json.loads(p.read_text(encoding='utf-8'));m['mode']='BATCH_FINISHED';m['receipts']=[{'job_id':j['id'],'article_id':a['id'],'article_version':a['version'],'content_hash':'changed','new_stored_complete_body':True}];batch._dump(p,m)
  result=batch.follow_up_manifest(p,max_seconds=30)
  self.assertEqual(result['records'][0]['status'],'SOURCE_CHANGED')
  self.assertEqual(db.one('SELECT status FROM jobs WHERE id=%s',(index['id'],))['status'],'queued')
 def test_channel_guard_rechecked_after_plan(self):
  j=self.job();p=self.manifest(j)
  with db.connection() as c:c.execute("UPDATE collection_channels SET state='AUTH_REQUIRED' WHERE channel_id='article_body'")
  before=db.one('SELECT status,attempts FROM jobs WHERE id=%s',(j['id'],))
  with patch.object(worker,'run_job',side_effect=AssertionError('must not run')):result=batch.execute(p,max_seconds=30,min_host_seconds=5)
  self.assertEqual(db.one('SELECT status,attempts FROM jobs WHERE id=%s',(j['id'],)),before)
  saved=json.loads(p.read_text(encoding='utf-8'));self.assertEqual(saved['receipts'][0]['reason'],'CHANNEL_AUTH_REQUIRED')
 def test_crash_after_completed_job_recovers_saved_receipt_without_new_claim(self):
  j=self.job();self.article(j['payload']['url']);p=self.manifest(j)
  batch.execute(p,max_seconds=30,min_host_seconds=5)
  saved=json.loads(p.read_text(encoding='utf-8'));saved['receipts']=[];saved['current_job_id']=j['id'];batch._dump(p,saved)
  with patch.object(worker,'run_job',side_effect=AssertionError('already complete')):result=batch.execute(p,max_seconds=30,min_host_seconds=5)
  self.assertEqual(result['totals']['existing_complete_body_reused'],1);self.assertEqual(db.one('SELECT attempts FROM jobs WHERE id=%s',(j['id'],))['attempts'],1)

if __name__=='__main__':unittest.main()
