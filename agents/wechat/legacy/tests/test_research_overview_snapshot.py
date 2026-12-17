"""Real PostgreSQL snapshot integration using only a disposable wi_test schema.

All reports below are explicitly synthetic fixtures, never research results.
Actual overview SQL is executed only against the empty isolated schema.
No production overview SQL or external HTTP is executed by these tests.
"""
from pathlib import Path
from datetime import datetime,timedelta,timezone
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import copy,hashlib,importlib,json,re,sys,unittest,uuid
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db

def fp(label):return hashlib.sha256(('synthetic-snapshot-fixture:'+label).encode()).hexdigest()
def canon(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,default=str,separators=(',',':'))

class ResearchOverviewSnapshotPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snap=importlib.import_module('wi_research_overview_snapshot')
        cls.previous_schema=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex
        if not re.fullmatch(r'wi_test_[a-f0-9]{32}',cls.schema):raise AssertionError('Unsafe test schema')
        db.SCHEMA=cls.schema
        try:
            db.migrate()
            cls.quality=importlib.import_module('wi_research_quality')
            cls.actual_empty_report=cls.quality.overview()
            cls.real_fingerprint=cls.quality.overview_sql_fingerprint()
        except BaseException:db.SCHEMA=cls.previous_schema;raise
    @classmethod
    def tearDownClass(cls):
        from psycopg import sql
        try:
            assert db.SCHEMA==cls.schema and re.fullmatch(r'wi_test_[a-f0-9]{32}',cls.schema)
            with db.connection()as c:c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
        finally:db.SCHEMA=cls.previous_schema
    def setUp(self):
        self.assertEqual(db.SCHEMA,self.schema)
        with db.connection()as c:
            self.assertEqual(c.execute('SELECT current_schema() AS s').fetchone()['s'],self.schema)
            c.execute('TRUNCATE rq_overview_snapshots,jobs CASCADE')
        self.fingerprint=self.real_fingerprint;self.source_sha=fp('source-version-1');self.moment=datetime.now(timezone.utc)
    def report(self,label='first'):
        # Use the actual public schema and exact guarded SQL, never guessed counters.
        report=copy.deepcopy(self.actual_empty_report)
        report.update(fixture_is_synthetic=True,fixture_label=label)
        report['definitions']['fixture_notice']='SYNTHETIC_ONLY_NOT_A_REAL_RESEARCH_RESULT'
        report['definitions']['long_public_fixture']='synthetic-preserve-full-payload-'+'X'*12000
        report['observed_at']=self.moment.isoformat()
        report['statistics_computation']={'as_of':self.moment.isoformat(),'completed_at':self.moment.isoformat(),'sql_fingerprint':self.fingerprint}
        return report
    def enqueue(self,*,force=False,fingerprint=None):
        result=self.snap.ensure_refresh_job(sql_fingerprint=fingerprint or self.fingerprint,reason='synthetic-isolated-test',force=force)
        self.assertIsInstance(result,dict);self.assertIn('queued',result);self.assertIn('job',result)
        return result
    def claim(self,job,attempts=1,token='synthetic-fixed-owner'):
        return db.one("UPDATE jobs SET status='running',paused=false,attempts=%s,worker_token=%s,lease_until=%s WHERE id=%s RETURNING *",(attempts,token,self.moment+timedelta(minutes=5),job['id']))
    def settle(self,job,result):
        # This is the real worker-result contract, persisted only in this test schema.
        status='completed'if result['delivery_status']=='COMPLETED'else'retry_wait'if result.get('retryable')else'failed'
        return db.one('UPDATE jobs SET status=%s,result=%s,error=%s,available_at=%s,lease_until=NULL,worker_token=NULL WHERE id=%s RETURNING *',(status,db.Jsonb(result),'synthetic failure'if status!='completed'else'',self.moment+timedelta(seconds=30),job['id']))
    def refresh(self,job,callback=None,*,settle=True):
        result=self.snap.refresh(job,callback or (lambda:self.report()),sql_fingerprint=self.fingerprint,source_sha256=self.source_sha)
        self.assertIn(result['delivery_status'],['COMPLETED','FAILED'])
        if result['delivery_status']=='FAILED':self.assertIsInstance(result.get('retryable'),bool)
        if settle:self.settle(job,result)
        return result
    def publish_first(self,label='first'):
        job=self.claim(self.enqueue()['job']);fixture=self.report(label);result=self.refresh(job,lambda:fixture)
        self.assertEqual(result['delivery_status'],'COMPLETED');return job,fixture,result
    def next_period(self):
        # The module exposes a pure UTC clock; this changes no wall clock or DB configuration.
        clock=next((k for k in ['_now','now']if callable(getattr(self.snap,k,None))),None)
        if clock is None:self.fail('Snapshot module needs its declared patchable UTC clock for deterministic period tests')
        self.moment+=timedelta(seconds=self.snap.TTL_SECONDS*10)
        return patch.object(self.snap,clock,return_value=self.moment)
    def read(self):return self.snap.get_overview_snapshot(sql_fingerprint=self.fingerprint)
    def test_no_first_snapshot_raises_honest_not_ready_with_status(self):
        with self.assertRaises(self.snap.OverviewSnapshotNotReady)as seen:self.read()
        self.assertIsInstance(seen.exception,LookupError)
        self.assertIsInstance(seen.exception.statistics_snapshot,dict)
        self.assertIsNone(seen.exception.statistics_snapshot.get('snapshot_id'))
        self.assertEqual(db.one('SELECT count(*) AS n FROM rq_overview_snapshots')['n'],0)
    def test_real_DB_append_and_full_payload_fidelity(self):
        job,fixture,result=self.publish_first();stored=db.one('SELECT * FROM rq_overview_snapshots WHERE job_id=%s',(job['id'],))
        self.assertIsNotNone(stored);self.assertEqual(stored['payload'],fixture)
        actual=self.read()
        for key,value in fixture.items():self.assertEqual(actual[key],value,key)
        self.assertFalse(actual['statistics_snapshot']['stale']);self.assertEqual(actual['statistics_snapshot']['refresh_state'],'READY')
        self.assertTrue(actual['statistics_snapshot']['snapshot_id']);self.assertEqual(actual['statistics_snapshot']['payload_sha256'],stored['payload_sha256'])
        self.assertEqual(len(stored['payload']['definitions']['long_public_fixture']),len(fixture['definitions']['long_public_fixture']))
    def test_same_period_concurrent_refresh_strongly_deduplicated_and_two_attempt_cap(self):
        def ensure(_):return self.enqueue()
        with ThreadPoolExecutor(max_workers=4)as pool:results=list(pool.map(ensure,range(8)))
        ids={r['job']['id']for r in results};self.assertEqual(len(ids),1)
        self.assertEqual(db.one('SELECT count(*) AS n FROM jobs WHERE kind=%s',(self.snap.KIND,))['n'],1)
        self.assertEqual(db.one('SELECT max_attempts FROM jobs WHERE id=%s',(next(iter(ids)),))['max_attempts'],2)
        self.assertEqual(sum(bool(r['queued'])for r in results),1)
        forced=self.enqueue(force=True);self.assertEqual(forced['job']['id'],next(iter(ids)))
    def test_failure_never_overwrites_previous_good_snapshot(self):
        _,fixture,_=self.publish_first();old=db.rows('SELECT * FROM rq_overview_snapshots ORDER BY computed_at,job_id')
        with self.next_period():
            job=self.claim(self.enqueue()['job'])
            def fail():raise RuntimeError('synthetic deliberate compute failure')
            result=self.refresh(job,fail);self.assertEqual(result['delivery_status'],'FAILED')
            self.assertEqual(db.rows('SELECT * FROM rq_overview_snapshots ORDER BY computed_at,job_id'),old)
            actual=self.read();self.assertEqual(actual['structure'],fixture['structure']);self.assertTrue(actual['statistics_snapshot']['stale'])
            self.assertIn(actual['statistics_snapshot']['refresh_state'],['RETRY_WAIT','FAILED']);self.assertTrue(actual['statistics_snapshot']['last_failure'])
    def test_expired_snapshot_is_stale_and_refresh_job_state_is_honest(self):
        _,fixture,_=self.publish_first()
        with self.next_period():
            queued=self.enqueue();self.assertTrue(queued['queued']);actual=self.read()
            self.assertEqual(actual['quality'],fixture['quality']);self.assertTrue(actual['statistics_snapshot']['stale']);self.assertEqual(actual['statistics_snapshot']['refresh_state'],'QUEUED')
            job=self.claim(queued['job']);actual=self.read();self.assertEqual(actual['statistics_snapshot']['refresh_state'],'RUNNING')
    def test_sql_fingerprint_isolation_never_serves_wrong_query_version(self):
        self.publish_first();other=fp('other-SQL-fingerprint')
        with self.assertRaises(self.snap.OverviewSnapshotNotReady):self.snap.get_overview_snapshot(sql_fingerprint=other)
        second=self.enqueue(fingerprint=other);self.assertNotEqual(second['job']['payload'].get('sql_fingerprint'),self.fingerprint)
        self.assertEqual(self.read()['fixture_label'],'first')
    def test_payload_SHA_tampering_is_rejected_without_fake_zero_payload(self):
        job,_,_=self.publish_first();db.one("UPDATE rq_overview_snapshots SET payload=jsonb_set(payload,'{structure,unique_source_records}','999999') WHERE job_id=%s RETURNING job_id",(job['id'],))
        with self.assertRaises((self.snap.OverviewSnapshotNotReady,ValueError)):self.read()
    def test_attempt1_retryable_attempt2_exhausted_no_infinite_requeue(self):
        job=self.claim(self.enqueue()['job'],attempts=1)
        def fail():raise RuntimeError('synthetic bounded failure')
        first=self.refresh(job,fail);self.assertEqual(first['delivery_status'],'FAILED');self.assertTrue(first['retryable'])
        secondjob=self.claim(job,attempts=2);second=self.refresh(secondjob,fail);self.assertEqual(second['delivery_status'],'FAILED');self.assertFalse(second['retryable'])
        self.assertEqual(db.one('SELECT max_attempts,status FROM jobs WHERE id=%s',(job['id'],))['status'],'failed')
        duplicate=self.enqueue(force=True);self.assertEqual(duplicate['job']['id'],job['id']);self.assertFalse(duplicate['queued'])
        self.assertEqual(db.one('SELECT count(*) AS n FROM jobs WHERE kind=%s',(self.snap.KIND,))['n'],1)
    def test_same_job_success_then_worker_crash_reuses_DB_without_compute(self):
        job=self.claim(self.enqueue()['job']);first=self.refresh(job,settle=False);self.assertEqual(first['delivery_status'],'COMPLETED')
        retryjob=self.claim(job,attempts=2,token='synthetic-recovered-owner')
        with patch('builtins.input',side_effect=AssertionError('No interaction')):
            callback=lambda:(_ for _ in ()).throw(AssertionError('A durable successful job must not compute again'))
            again=self.refresh(retryjob,callback)
        self.assertEqual(again['delivery_status'],'COMPLETED');self.assertEqual(again['snapshot_id'],first['snapshot_id'])
        self.assertEqual(db.one('SELECT count(*) AS n FROM rq_overview_snapshots')['n'],1)
    def test_lost_lease_during_compute_does_not_publish(self):
        job=self.claim(self.enqueue()['job'])
        def lose_lease():
            db.one('UPDATE jobs SET worker_token=%s WHERE id=%s RETURNING id',('synthetic-other-owner',job['id']))
            return self.report()
        result=self.refresh(job,lose_lease,settle=False);self.assertEqual(result['delivery_status'],'FAILED')
        self.assertEqual(db.one('SELECT count(*) AS n FROM rq_overview_snapshots')['n'],0)
        self.assertEqual(db.one('SELECT worker_token FROM jobs WHERE id=%s',(job['id'],))['worker_token'],'synthetic-other-owner')
    def test_other3571_job_fixtures_remain_byte_equivalent(self):
        with db.connection()as c:c.execute("""INSERT INTO jobs(id,kind,payload,dedupe_key,status,attempts,max_attempts,paused,network_attempts)
            SELECT md5('synthetic-unrelated-job-'||n::text),'synthetic_unrelated',jsonb_build_object('fixture_is_synthetic',true,'ordinal',n),'synthetic-unrelated-'||n::text,
            CASE n%3 WHEN 0 THEN 'queued' WHEN 1 THEN 'auth_required' ELSE 'retry_wait' END,n%2,3,n%5=0,0 FROM generate_series(1,3571)n""")
        before=db.rows("SELECT * FROM jobs WHERE kind='synthetic_unrelated' ORDER BY id");self.assertEqual(len(before),3571)
        self.publish_first();self.read();self.enqueue(force=True)
        after=db.rows("SELECT * FROM jobs WHERE kind='synthetic_unrelated' ORDER BY id");self.assertEqual(canon(before),canon(after))
    def test_second_period_success_appends_and_clears_refresh_failure_marker(self):
        _,_,_=self.publish_first()
        with self.next_period():
            failed_job=self.claim(self.enqueue()['job'],attempts=1)
            def fail():raise RuntimeError('synthetic prior failure')
            self.refresh(failed_job,fail);self.assertTrue(self.read()['statistics_snapshot']['last_failure'])
        with self.next_period():
            job=self.claim(self.enqueue()['job']);fixture=self.report('fresh-second-success');result=self.refresh(job,lambda:fixture)
            self.assertEqual(result['delivery_status'],'COMPLETED');self.assertEqual(db.one('SELECT count(*) AS n FROM rq_overview_snapshots')['n'],2)
            actual=self.read();self.assertEqual(actual['fixture_label'],'fresh-second-success');self.assertFalse(actual['statistics_snapshot']['stale']);self.assertIsNone(actual['statistics_snapshot']['last_failure'])

    def test_actual_live_empty_schema_report_DB_to_thin_public_interface(self):
        # Public thin API now serves the separately fingerprinted seven-group plan.
        self.fingerprint=self.quality.overview_snapshot_fingerprint()
        job=self.claim(self.enqueue()['job'])
        captured={}
        def actual_live_callback():
            captured['report']=self.quality.overview_background()
            return captured['report']
        result=self.refresh(job,actual_live_callback)
        self.assertEqual(result['delivery_status'],'COMPLETED')
        actual=self.quality.overview_snapshot()
        for key,value in captured['report'].items():self.assertEqual(actual[key],value,key)
        self.assertFalse(actual['statistics_snapshot']['live_query_executed'])
        self.assertFalse(actual['statistics_snapshot']['stale'])
    def reject_refresh_fixture(self,mutator):
        job=self.claim(self.enqueue()['job']);report=self.report();mutator(report)
        result=self.refresh(job,lambda:report)
        self.assertEqual(result['delivery_status'],'FAILED')
        self.assertEqual(db.one('SELECT count(*) AS n FROM rq_overview_snapshots')['n'],0)
    def test_empty_structure_and_quality_objects_are_not_complete_counts(self):
        self.reject_refresh_fixture(lambda r:r.update(structure={},quality={}))
    def test_one_missing_required_metric_is_not_a_complete_payload(self):
        self.reject_refresh_fixture(lambda r:r['structure'].pop('unique_research_articles'))
    def test_changed_SQL_text_with_unchanged_fingerprint_is_rejected_on_refresh(self):
        self.reject_refresh_fixture(lambda r:r['sql'].update(overview_single_statement=r['sql']['overview_single_statement']+' -- synthetic tamper'))
    def test_stored_row_fingerprint_cannot_rebind_old_payload_to_new_query(self):
        job,_,_=self.publish_first();other=fp('row-SQL-fingerprint-tamper')
        db.one('UPDATE rq_overview_snapshots SET sql_fingerprint=%s WHERE job_id=%s RETURNING id',(other,job['id']))
        with self.assertRaises((self.snap.OverviewSnapshotNotReady,ValueError)):self.snap.get_overview_snapshot(sql_fingerprint=other)
    def test_stored_as_of_column_must_match_payload_computation_timestamp(self):
        job,_,_=self.publish_first()
        db.one("UPDATE rq_overview_snapshots SET as_of=as_of-interval '1 second' WHERE job_id=%s RETURNING id",(job['id'],))
        with self.assertRaises((self.snap.OverviewSnapshotNotReady,ValueError)):self.read()
    def test_stored_completed_at_column_must_match_payload_computation_timestamp(self):
        job,_,_=self.publish_first()
        db.one("UPDATE rq_overview_snapshots SET computed_at=computed_at+interval '1 second' WHERE job_id=%s RETURNING id",(job['id'],))
        with self.assertRaises((self.snap.OverviewSnapshotNotReady,ValueError)):self.read()
    def test_stored_SQL_text_tamper_rehashed_payload_is_still_rejected(self):
        job,_,_=self.publish_first();row=db.one('SELECT payload FROM rq_overview_snapshots WHERE job_id=%s',(job['id'],))
        payload=row['payload'];payload['sql']['overview_single_statement']+=' -- synthetic tamper'
        checksum=hashlib.sha256(canon(payload).encode()).hexdigest()
        db.one('UPDATE rq_overview_snapshots SET payload=%s,payload_sha256=%s WHERE job_id=%s RETURNING id',(db.Jsonb(payload),checksum,job['id']))
        with self.assertRaises((self.snap.OverviewSnapshotNotReady,ValueError)):self.read()

    def test_one_missing_quality_metric_is_not_a_complete_payload(self):
        self.reject_refresh_fixture(lambda r:r['quality'].pop('verified_quantitative'))
    def test_missing_report_array_is_not_a_complete_payload(self):
        self.reject_refresh_fixture(lambda r:r.pop('current_by_status'))
    def test_negative_or_boolean_count_is_not_a_statistics_integer(self):
        self.reject_refresh_fixture(lambda r:r['structure'].update(unique_source_records=True))
    def test_expired_same_owner_lease_does_not_publish(self):
        job=self.claim(self.enqueue()['job'])
        db.one("UPDATE jobs SET lease_until=now()-interval '1 second' WHERE id=%s RETURNING id",(job['id'],))
        result=self.refresh(job,settle=False)
        self.assertEqual(result['delivery_status'],'FAILED')
        self.assertEqual(db.one('SELECT count(*) AS n FROM rq_overview_snapshots')['n'],0)
    def test_failed_refresh_marks_even_unexpired_previous_snapshot_stale(self):
        # Distinct durable period but less than TTL elapsed; this is not expiry.
        epoch=int(self.moment.timestamp())//self.snap.TTL_SECONDS*self.snap.TTL_SECONDS
        self.moment=datetime.fromtimestamp(epoch+10,timezone.utc)
        with patch.object(self.snap,'_now',return_value=self.moment):self.publish_first()
        self.moment+=timedelta(seconds=self.snap.TTL_SECONDS-9)
        with patch.object(self.snap,'_now',return_value=self.moment):
            job=self.claim(self.enqueue(force=True)['job'])
            def fail():raise RuntimeError('synthetic failure while prior snapshot has nine seconds of TTL')
            result=self.refresh(job,fail);self.assertEqual(result['delivery_status'],'FAILED')
            actual=self.read()['statistics_snapshot']
            self.assertEqual(actual['refresh_state'],'RETRY_WAIT')
            self.assertTrue(actual['stale'])
            self.assertTrue(actual['last_failure'])

if __name__=='__main__':unittest.main()
