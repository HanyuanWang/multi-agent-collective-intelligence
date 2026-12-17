"""Real PG proves shared-provider waiting is distinct from attempted failures."""
import threading,uuid,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'.vendor'))
from unittest.mock import patch
from test_store import IsolatedPostgresTest
from rt_agent import acquisition,github_monitor,monitor_store as ms,store,worker


class MonitorRetryWaitTests(IsolatedPostgresTest):
    def setUp(self):
        store.one('UPDATE monitor_subscriptions SET enabled=false RETURNING id')
    def job(self,retries=11):
        mon=ms.register('SYNTHETIC retry distinction','github_repository',{'url':'https://github.com/Synthetic/'+uuid.uuid4().hex},86400)
        ms.schedule_due();jid=store.one('SELECT active_job_id FROM monitor_subscriptions WHERE id=%s',(mon['id'],))['active_job_id']
        cursor={'phase':'tags','tags_page':2,'SYNTHETIC_saved_cursor':True}
        cp={'pages':3,'metadata_seen':123,'deep_jobs':[],'retry':retries}
        store.checkpoint(jid,'SYNTHETIC_saved_page',cp,cursor)
        return store.job(jid),cursor
    def exercise(self,error,retries=11):
        job,cursor=self.job(retries)
        with patch.object(github_monitor,'check_repository',side_effect=error),patch.object(store,'check_source') as source_check:
            worker.run_job(job,threading.Event())
        row=store.job(job['id'])
        self.assertEqual('retry_wait',row['status']);self.assertEqual(cursor,row['cursor'])
        self.assertEqual(123,row['checkpoint']['metadata_seen']);self.assertEqual(3,row['checkpoint']['pages'])
        return row,source_check
    def test_shared_rate_cooldown_before_request_keeps_retry_and_uses_upstream_due(self):
        row,source=self.exercise(acquisition.AcquisitionError('SYNTHETIC shared cooldown',code='rate_limited',retry_after=90,request_started=False))
        self.assertEqual(11,row['checkpoint']['retry']);self.assertFalse(row['error']['retry_counted'])
        self.assertIs(False,row['error']['request_started']);source.assert_not_called()
        delay=(row['next_run_at']-row['updated_at']).total_seconds()
        self.assertGreaterEqual(delay,89);self.assertLess(delay,96)
        self.assertEqual('monitor_wait',row['stage'])
    def test_provider_busy_lock_without_explicit_flag_never_increments_failures(self):
        row,source=self.exercise(acquisition.AcquisitionError('SYNTHETIC provider lock',code='provider_busy',retry_after=15))
        self.assertEqual(11,row['checkpoint']['retry']);self.assertFalse(row['error']['retry_counted']);source.assert_not_called()
        delay=(row['next_run_at']-row['updated_at']).total_seconds()
        self.assertGreaterEqual(delay,14);self.assertLess(delay,21)
    def test_real_http429_counts_attempt_and_respects_retry_after(self):
        row,source=self.exercise(acquisition.AcquisitionError('SYNTHETIC HTTP 429',code='rate_limited',retry_after=900,request_started=True),retries=2)
        self.assertEqual(3,row['checkpoint']['retry']);self.assertTrue(row['error']['retry_counted']);self.assertIs(True,row['error']['request_started'])
        source.assert_called_once();self.assertEqual('failed',source.call_args.args[2])
        delay=(row['next_run_at']-row['updated_at']).total_seconds()
        self.assertGreaterEqual(delay,899);self.assertLess(delay,906)
    def test_unknown_request_flag_on_rate_failure_remains_counted(self):
        row,source=self.exercise(acquisition.AcquisitionError('SYNTHETIC HTTP 429 legacy exception',code='rate_limited',retry_after=120),retries=1)
        self.assertEqual(2,row['checkpoint']['retry']);self.assertTrue(row['error']['retry_counted'])
        self.assertIsNone(row['error']['request_started']);source.assert_called_once()
