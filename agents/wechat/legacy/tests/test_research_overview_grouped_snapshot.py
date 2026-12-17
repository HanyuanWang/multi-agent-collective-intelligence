"""Seven real SQL groups, only in a disposable wi_test PostgreSQL schema.

No production query or external HTTP. Empty test-schema reports are actual DB
statistics; mutated copies are explicit synthetic integrity-failure fixtures.
"""
from pathlib import Path
from datetime import datetime,timedelta,timezone
from contextlib import contextmanager
from unittest.mock import patch
import copy,hashlib,importlib,json,re,sys,unittest,uuid
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
GROUP_NAMES=['structure_observations','quality_quantities','source_evidence_coverage','verification_backlog','latest_reviewed_cases','body_chain_coverage','history_corrections']

def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),default=str)
def sha(value):return hashlib.sha256(value.encode()).hexdigest()

class GroupedResearchOverviewSnapshotPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snap=importlib.import_module('wi_research_overview_snapshot')
        cls.quality=importlib.import_module('wi_research_quality')
        cls.previous_schema=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex
        assert re.fullmatch(r'wi_test_[a-f0-9]{32}',cls.schema)
        db.SCHEMA=cls.schema
        try:
            db.migrate()
            cls.plan=cls.quality.overview_snapshot_plan()
            cls.fingerprint=cls.quality.overview_snapshot_fingerprint()
            cls.grouped_report=cls.quality.overview_background()
            cls.single_report=cls.quality.overview()
        except BaseException:
            cls._drop_owned_schema();db.SCHEMA=cls.previous_schema;raise
    @classmethod
    def _drop_owned_schema(cls):
        from psycopg import sql
        assert db.SCHEMA==cls.schema and re.fullmatch(r'wi_test_[a-f0-9]{32}',cls.schema)
        with db.connection()as c:c.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(cls.schema)))
    @classmethod
    def tearDownClass(cls):
        try:cls._drop_owned_schema()
        finally:db.SCHEMA=cls.previous_schema
    def setUp(self):
        with db.connection()as c:
            self.assertEqual(c.execute('SELECT current_schema() AS s').fetchone()['s'],self.schema)
            c.execute('TRUNCATE rq_overview_snapshots,jobs CASCADE')
        self.source_sha=sha('SYNTHETIC_TEST_ONLY_CURRENT_SOURCE')
    def fixture(self):
        report=copy.deepcopy(self.grouped_report)
        report['definitions']['synthetic_integrity_mutation_fixture']=True
        return report
    def claim(self,fingerprint=None):
        job=self.snap.ensure_refresh_job(sql_fingerprint=fingerprint or self.fingerprint,reason='synthetic-grouped-test')['job']
        return db.one("UPDATE jobs SET status='running',paused=false,attempts=1,worker_token='synthetic-grouped-owner',lease_until=%s WHERE id=%s RETURNING *",(datetime.now(timezone.utc)+timedelta(minutes=5),job['id']))
    def refresh(self,callback,*,fingerprint=None,job=None):
        job=job or self.claim(fingerprint)
        result=self.snap.refresh(job,callback,sql_fingerprint=fingerprint or self.fingerprint,source_sha256=self.source_sha)
        state='completed'if result['delivery_status']=='COMPLETED'else'retry_wait'if result.get('retryable')else'failed'
        db.one('UPDATE jobs SET status=%s,result=%s,error=%s,lease_until=NULL,worker_token=NULL WHERE id=%s RETURNING id',(state,db.Jsonb(result),result.get('error',''),job['id']))
        return result,job
    def reject_fixture(self,mutator):
        report=self.fixture();mutator(report)
        result,job=self.refresh(lambda:report)
        self.assertEqual(result['delivery_status'],'FAILED')
        self.assertEqual(db.one('SELECT count(*) AS n FROM rq_overview_snapshots')['n'],0)
        return result
    def publish(self):
        result,job=self.refresh(lambda:self.fixture())
        self.assertEqual(result['delivery_status'],'COMPLETED')
        return result,job
    def test_plan_manifest_is_exact_seven_ordered_SQL_groups_and_stable_fingerprint(self):
        self.assertEqual(self.plan['execution_mode'],'GROUPED_REPEATABLE_READ')
        self.assertEqual(self.plan['isolation_level'],'REPEATABLE READ READ ONLY')
        self.assertEqual([g['name']for g in self.plan['groups']],GROUP_NAMES)
        self.assertEqual(len(self.plan['groups']),7)
        self.assertTrue(all(isinstance(g['sql'],str)and g['sql']for g in self.plan['groups']))
        self.assertEqual(self.fingerprint,sha(canonical(self.plan)))
        self.assertNotEqual(self.fingerprint,self.quality.overview_sql_fingerprint())
        changed=self.quality.overview_snapshot_plan();changed['groups'][0]['sql']+=' -- synthetic mutation'
        self.assertEqual(self.quality.overview_snapshot_plan(),self.plan)
        self.assertEqual(self.quality.overview_snapshot_fingerprint(),self.fingerprint)
    def test_actual_same_RR_transaction_groups_DB_append_to_public_thin_interface(self):
        captured={}
        def compute():captured['report']=self.quality.overview_background();return captured['report']
        result,job=self.refresh(compute)
        self.assertEqual(result['delivery_status'],'COMPLETED')
        row=db.one('SELECT * FROM rq_overview_snapshots WHERE job_id=%s',(job['id'],))
        self.assertEqual(row['payload'],captured['report'])
        report=self.quality.overview_snapshot()
        for key,value in captured['report'].items():self.assertEqual(report[key],value,key)
        comp=report['statistics_computation'];groups=comp['executed_groups']
        self.assertEqual(comp['execution_mode'],'GROUPED_REPEATABLE_READ')
        self.assertEqual(comp['plan_fingerprint'],self.fingerprint);self.assertEqual(comp['sql_fingerprint'],self.fingerprint)
        self.assertEqual([g['name']for g in groups],GROUP_NAMES)
        self.assertTrue(comp['snapshot_token'])
        self.assertEqual({g['snapshot_token']for g in groups},{comp['snapshot_token']})
        self.assertEqual({g['as_of']for g in groups},{comp['as_of']})
        for actual,planned in zip(groups,self.plan['groups']):self.assertEqual(actual['sql_sha256'],sha(planned['sql']))
        self.assertFalse(report['statistics_snapshot']['stale'])
        self.assertFalse(report['statistics_snapshot']['live_query_executed'])
    def test_grouped_and_single_actual_empty_schema_numeric_payloads_equivalent(self):
        for key in ('structure','quality','pilot_by_cohort','current_by_status','historical_by_status','quantity_types'):
            self.assertEqual(self.grouped_report[key],self.single_report[key],key)
    def test_missing_one_executed_group_is_rejected(self):
        self.reject_fixture(lambda r:r['statistics_computation']['executed_groups'].pop())
    def test_executed_groups_out_of_order_are_rejected(self):
        def mutate(r):r['statistics_computation']['executed_groups'][0:2]=list(reversed(r['statistics_computation']['executed_groups'][0:2]))
        self.reject_fixture(mutate)
    def test_duplicate_execution_group_is_rejected(self):
        def mutate(r):r['statistics_computation']['executed_groups'][1]=copy.deepcopy(r['statistics_computation']['executed_groups'][0])
        self.reject_fixture(mutate)
    def test_extra_execution_group_is_rejected(self):
        self.reject_fixture(lambda r:r['statistics_computation']['executed_groups'].append(copy.deepcopy(r['statistics_computation']['executed_groups'][-1])))
    def test_group_SQL_sha_mismatch_is_rejected(self):
        self.reject_fixture(lambda r:r['statistics_computation']['executed_groups'][2].update(sql_sha256='0'*64))
    def test_one_group_other_snapshot_token_is_rejected(self):
        self.reject_fixture(lambda r:r['statistics_computation']['executed_groups'][2].update(snapshot_token='synthetic-other-snapshot'))
    def test_top_level_other_snapshot_token_is_rejected(self):
        self.reject_fixture(lambda r:r['statistics_computation'].update(snapshot_token='synthetic-other-snapshot'))
    def test_missing_snapshot_identity_is_rejected(self):
        self.reject_fixture(lambda r:r['statistics_computation'].pop('snapshot_token'))
    def test_one_group_other_as_of_timestamp_is_rejected(self):
        self.reject_fixture(lambda r:r['statistics_computation']['executed_groups'][2].update(as_of='2000-01-01T00:00:00+00:00'))
    def test_top_level_as_of_different_from_executed_groups_is_rejected(self):
        self.reject_fixture(lambda r:r['statistics_computation'].update(as_of='2000-01-01T00:00:00+00:00'))
    def test_forged_full_plan_SQL_with_same_fingerprint_is_rejected(self):
        self.reject_fixture(lambda r:r['sql']['overview_grouped_plan']['groups'][2].update(sql='SELECT 999 AS synthetic_forgery'))
    def test_plan_group_order_changed_with_same_fingerprint_is_rejected(self):
        self.reject_fixture(lambda r:r['sql']['overview_grouped_plan']['groups'].reverse())
    def test_plan_group_missing_with_same_fingerprint_is_rejected(self):
        self.reject_fixture(lambda r:r['sql']['overview_grouped_plan']['groups'].pop())
    def test_plan_fingerprint_mismatch_is_rejected(self):
        self.reject_fixture(lambda r:r['statistics_computation'].update(plan_fingerprint='0'*64))
    def test_different_execution_mode_is_rejected(self):
        self.reject_fixture(lambda r:r['statistics_computation'].update(execution_mode='READ_COMMITTED_SEPARATE_CONNECTIONS'))
    def test_old_single_SQL_payload_cannot_borrow_new_plan_fingerprint(self):
        report=copy.deepcopy(self.single_report);report['statistics_computation']['sql_fingerprint']=self.fingerprint
        result,job=self.refresh(lambda:report)
        self.assertEqual(result['delivery_status'],'FAILED')
        self.assertEqual(db.one('SELECT count(*) AS n FROM rq_overview_snapshots')['n'],0)
    def test_old_single_snapshot_not_served_as_new_grouped_API_snapshot(self):
        old=self.quality.overview_sql_fingerprint()
        result,job=self.refresh(lambda:copy.deepcopy(self.single_report),fingerprint=old)
        self.assertEqual(result['delivery_status'],'COMPLETED')
        with self.assertRaises(self.snap.OverviewSnapshotNotReady):self.quality.overview_snapshot()
        # Changing only DB fp must not rebind immutable old single payload.
        db.one('UPDATE rq_overview_snapshots SET sql_fingerprint=%s WHERE job_id=%s RETURNING id',(self.fingerprint,job['id']))
        with self.assertRaises(self.snap.OverviewSnapshotNotReady):self.quality.overview_snapshot()
    def test_rehashed_stored_execution_metadata_tamper_is_rejected_on_read(self):
        result,job=self.publish();row=db.one('SELECT payload FROM rq_overview_snapshots WHERE job_id=%s',(job['id'],))
        report=row['payload'];report['statistics_computation']['executed_groups'][2]['snapshot_token']='synthetic-other-snapshot'
        db.one('UPDATE rq_overview_snapshots SET payload=%s,payload_sha256=%s WHERE job_id=%s RETURNING id',(db.Jsonb(report),sha(canonical(report)),job['id']))
        with self.assertRaises(self.snap.OverviewSnapshotNotReady):self.quality.overview_snapshot()
    def test_late_real_group_failure_never_publishes_earlier_partial_groups(self):
        real_connection=db.connection;calls=[];target=self.plan['groups'][3]['sql']
        mapping={g['sql']:g['name']for g in self.plan['groups']}
        class Proxy:
            def __init__(self,connection):self.connection=connection
            def __getattr__(self,key):return getattr(self.connection,key)
            def execute(self,sql,*args,**kwargs):
                if sql in mapping:calls.append(mapping[sql])
                if sql==target:raise RuntimeError('SYNTHETIC late group failure after three real SQL results')
                return self.connection.execute(sql,*args,**kwargs)
        @contextmanager
        def instrumented():
            with real_connection()as connection:yield Proxy(connection)
        job=self.claim()
        with patch.object(db,'connection',side_effect=instrumented):
            result=self.snap.refresh(job,self.quality.overview_background,sql_fingerprint=self.fingerprint,source_sha256=self.source_sha)
        self.assertEqual(result['delivery_status'],'FAILED')
        self.assertEqual(calls,GROUP_NAMES[:4])
        self.assertEqual(db.one('SELECT count(*) AS n FROM rq_overview_snapshots')['n'],0)
    def test_thin_read_never_calls_live_grouped_or_single_SQL(self):
        self.publish()
        with patch.object(self.quality,'overview_background',side_effect=AssertionError('No live computation on read')),patch.object(self.quality,'overview',side_effect=AssertionError('No single SQL on read')):
            report=self.quality.overview_snapshot()
        self.assertFalse(report['statistics_snapshot']['live_query_executed'])

if __name__=='__main__':unittest.main()
