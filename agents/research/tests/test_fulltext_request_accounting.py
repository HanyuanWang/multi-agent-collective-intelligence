"""Real PG budget settlement with synthetic transport; no production/source calls."""
import os,sys,tempfile,unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from rt_agent import acquisition as a,fulltext_runtime,pipeline,history,store
from test_store import IsolatedPostgresTest

class RequestActivityTests(unittest.TestCase):
    def test_actual_failed_connection_is_counted(self):
        with tempfile.TemporaryDirectory() as folder:
            state=Path(folder)/'state.json'
            @contextmanager
            def free(provider):yield state
            with patch.dict(os.environ,{'RT_DATA_DIR':folder,'RT_RAW_DIR':folder+'/raw'}),patch.object(a,'_provider_lock',free),patch.object(a,'_request_once',side_effect=a.AcquisitionError('SYNTHETIC connection failed',code='network_error')):
                with a.request_activity() as activity:
                    with self.assertRaises(a.AcquisitionError):a.fetch('https://example.org/synthetic')
                self.assertEqual(1,activity['attempts'])
    def test_provider_wait_never_begins_transport(self):
        with tempfile.TemporaryDirectory() as folder:
            @contextmanager
            def busy(provider):
                raise a.AcquisitionError('SYNTHETIC busy',code='provider_busy')
                yield
            with patch.dict(os.environ,{'RT_DATA_DIR':folder,'RT_RAW_DIR':folder+'/raw'}),patch.object(a,'_provider_lock',busy),patch.object(a,'_request_once') as transport:
                with a.request_activity() as activity:
                    with self.assertRaises(a.AcquisitionError):a.fetch('https://example.org/synthetic')
                self.assertEqual(0,activity['attempts']);transport.assert_not_called()
    def test_nested_activity_propagates_and_is_reset(self):
        with a.request_activity() as outer:
            with a.request_activity() as inner:inner['attempts']+=2
            self.assertEqual(2,outer['attempts'])
        self.assertIsNone(a._REQUEST_ACTIVITY.get())
    def test_explicit_started_busy_error_cannot_refund_prior_network(self):
        with patch.object(store,'one') as write:
            self.assertFalse(fulltext_runtime.refund_unstarted({'role':'fulltext','window_start':'SYNTHETIC'},a.AcquisitionError('wait after prior request',code='provider_busy',request_started=True)))
            write.assert_not_called()

class FulltextRequestAccountingTests(IsolatedPostgresTest):
    def setUp(self):
        store.one("INSERT INTO budget_windows(role,daily_limit,used) VALUES('fulltext',20,0) ON CONFLICT(role) DO UPDATE SET daily_limit=20,used=0,window_start=CURRENT_DATE RETURNING role")
    def task(self):
        with store.connection() as conn:
            identifier=history.enqueue(conn,'fulltext','SYNTHETIC-accounting',store.identifier(),{})
        return store.one('SELECT * FROM pipeline_queue WHERE id=%s',(identifier,))
    def run_acquire(self,task,identifier):
        ticket={};self.assertTrue(pipeline.reserve_budget('fulltext',ticket)[0]);task['_fulltext_budget_ticket']=ticket
        return a._acquire_arxiv({'url':'https://arxiv.org/abs/'+identifier,'kind':'paper','metadata':{}})
    def test_busy_phase_jitter_preserves_existing_retry_and_cursor(self):
        from psycopg.types.json import Jsonb
        task=self.task();task['retry_count']=9;task['cursor']={'offset':500}
        store.one('UPDATE pipeline_queue SET retry_count=9,cursor=%s WHERE id=%s RETURNING id',(Jsonb(task['cursor']),task['id']))
        with patch.object(pipeline,'fulltext',side_effect=a.AcquisitionError('SYNTHETIC provider lock',code='provider_busy',retry_after=15)),patch('rt_agent.provider_wait.random.uniform',return_value=2.75):
            pipeline.process(task)
        row=store.one('SELECT *,extract(epoch FROM next_run_at-now()) delay FROM pipeline_queue WHERE id=%s',(task['id'],))
        self.assertEqual(9,row['retry_count']);self.assertEqual(task['cursor'],row['cursor'])
        self.assertGreater(row['delay'],16);self.assertLessEqual(row['delay'],17.75)
        self.assertEqual(0,store.one("SELECT used FROM budget_windows WHERE role='fulltext'")['used'])

    def test_versioned_and_unknown_id_busy_are_waits_with_zero_budget(self):
        for identifier in ('2501.12345v1','2501.12345'):
            task=self.task()
            @contextmanager
            def busy(provider):
                raise a.AcquisitionError('SYNTHETIC shared request wait',code='provider_busy',retry_after=15)
                yield
            with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'RT_DATA_DIR':folder,'RT_RAW_DIR':folder+'/raw'}),patch.object(a,'_provider_lock',busy),patch.object(a,'_request_once') as transport,patch.object(pipeline,'fulltext',side_effect=lambda t:self.run_acquire(t,identifier)):
                pipeline.process(task)
            self.assertEqual(0,store.one("SELECT used FROM budget_windows WHERE role='fulltext'")['used'])
            saved=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],))
            self.assertEqual('retry_wait',saved['state']);self.assertEqual('provider_busy',saved['error']['code'])
            self.assertEqual(0,saved['retry_count']);transport.assert_not_called()
    def test_metadata_connection_attempt_then_body_wait_consumes_one_dispatch(self):
        task=self.task();calls=[]
        with tempfile.TemporaryDirectory() as folder:
            state=Path(folder)/'state.json'
            @contextmanager
            def first_free(provider):
                calls.append(provider)
                if len(calls)>1:raise a.AcquisitionError('SYNTHETIC other worker acquired source',code='provider_busy')
                yield state
            with patch.dict(os.environ,{'RT_DATA_DIR':folder,'RT_RAW_DIR':folder+'/raw'}),patch.object(a,'_provider_lock',first_free),patch.object(a,'_request_once',side_effect=a.AcquisitionError('SYNTHETIC actual connection failure',code='network_error')) as transport,patch.object(pipeline,'fulltext',side_effect=lambda t:self.run_acquire(t,'2501.12345v1')):
                pipeline.process(task)
            self.assertEqual(1,transport.call_count)
        self.assertEqual(1,store.one("SELECT used FROM budget_windows WHERE role='fulltext'")['used'])
        self.assertEqual(1,task['_fulltext_request_activity']['attempts'])
        saved=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],))
        self.assertEqual('provider_busy',saved['error']['code']);self.assertEqual('retry_wait',saved['state'])

    def test_preflight_cooldown_preserves_old_retry_count_and_uses_source_delay(self):
        task=self.task();task['retry_count']=7
        store.one('UPDATE pipeline_queue SET retry_count=7 WHERE id=%s RETURNING id',(task['id'],))
        @contextmanager
        def cooldown(provider):
            raise a.AcquisitionError('SYNTHETIC local cooldown',code='rate_limited',retry_after=45,request_started=False)
            yield
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'RT_DATA_DIR':folder,'RT_RAW_DIR':folder+'/raw'}),patch.object(a,'_provider_lock',cooldown),patch.object(pipeline,'fulltext',side_effect=lambda t:self.run_acquire(t,'2501.12345')):
            pipeline.process(task)
        row=store.one('SELECT *,extract(epoch FROM next_run_at-now()) delay FROM pipeline_queue WHERE id=%s',(task['id'],))
        self.assertEqual(7,row['retry_count']);self.assertLessEqual(row['delay'],45);self.assertGreater(row['delay'],35)
        self.assertEqual(0,store.one("SELECT used FROM budget_windows WHERE role='fulltext'")['used'])

if __name__=='__main__':unittest.main()
