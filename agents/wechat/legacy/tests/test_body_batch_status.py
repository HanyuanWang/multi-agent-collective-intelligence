"""Status denominators checked against immutable rows in disposable PG schemas."""
import copy,sys,unittest
from datetime import datetime,timezone,timedelta
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_body_batch_status as status
import wi_article_quality as quality
from tests import test_body_batch as base

class BodyStatusPGTests(unittest.TestCase):
 setUpClass=classmethod(base.BodyBatchPGTests.setUpClass.__func__)
 tearDownClass=classmethod(base.BodyBatchPGTests.tearDownClass.__func__)
 setUp=base.BodyBatchPGTests.setUp
 job=base.BodyBatchPGTests.job
 article=base.BodyBatchPGTests.article
 def fixture(self):
  job=self.job();url=job['payload']['url']
  before=db.save_article({'url':url,'title':'Synthetic AI reported study','source_kind':'official','analysis_allowed':False,'integrity_status':'TITLE_ONLY','markdown':'','paragraphs':[]})
  started=datetime.now(timezone.utc).isoformat();after=self.article(url);quality.record_article_quality(after['id'])
  receipt={'job_id':job['id'],'status':'partial','observed_at':datetime.now(timezone.utc).isoformat(),'article_id':after['id'],'article_version':after['version'],'content_hash':after['content_hash'],
    'resolved_before_version':before['version'],'resolved_before_hash':before['content_hash'],'budgeted_logical_requests':0}
  m={'batch_id':db.uid(),'mode':'BATCH_FINISHED','first_started_at':started,'receipt_file':'synthetic-only','jobs':[{'job_id':job['id'],'url':url}],
    'baselines':{job['id']:{'started_at':started}},'receipts':[receipt]}
  return m
 def test_replay_counted_once_and_complete_growth_comes_from_db(self):
  m=self.fixture()
  with patch.object(status,'_manifests',return_value=([m,copy.deepcopy(m)],{})):
   result=status._build()
  self.assertEqual(result['today']['executed_jobs'],1)
  self.assertEqual(result['today']['new_raw_article_records'],0)
  self.assertEqual(result['today']['new_stored_complete_bodies'],1)
  self.assertEqual(result['today']['new_eligible_complete_bodies'],1)
  self.assertIsNone(result['monetary_cost'])
 def test_retry_attempt_counts_are_distinct_from_unique_jobs(self):
  m=self.fixture();m['receipts'][0]['budgeted_logical_requests']=1
  retry=copy.deepcopy(m);retry['batch_id']=db.uid();job_id=m['receipts'][0]['job_id']
  retry['baselines'][job_id]['started_at']=(datetime.fromisoformat(m['baselines'][job_id]['started_at'])+timedelta(seconds=1)).isoformat()
  receipt=retry['receipts'][0];receipt['status']='completed'
  receipt['resolved_before_version']=receipt['article_version'];receipt['resolved_before_hash']=receipt['content_hash']
  with patch.object(status,'_manifests',return_value=([retry,m],{})):result=status._build()
  self.assertEqual(result['today']['executed_jobs'],1)
  self.assertEqual(result['today']['executed_attempts'],2)
  self.assertEqual(result['today']['job_statuses'],{'completed':1})
  self.assertEqual(result['today']['attempt_statuses'],{'completed':1,'partial':1})
  self.assertEqual(result['today']['new_eligible_complete_bodies'],1)
  self.assertEqual(sum(x['attempted_jobs'] for x in result['host_success'].values()),2)
 def test_unknown_hash_never_counts_as_verified_growth(self):
  m=self.fixture();m['receipts'][0]['content_hash']='wrong'
  with patch.object(status,'_manifests',return_value=([m],{})):result=status._build()
  self.assertEqual(result['today']['new_eligible_complete_bodies'],0)
  self.assertEqual(len(result['today']['metric_unknown_jobs']),1)

if __name__=='__main__':unittest.main()
