"""Real PostgreSQL synthetic jobs: preflight waits are not failed requests."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from psycopg.types.json import Jsonb
from test_store import IsolatedPostgresTest, synthetic_document
from test_worker import candidate
from rt_agent import acquisition, store, worker


class WorkerProviderWaitTests(IsolatedPostgresTest):
    def job(self, candidate_retry=11, retry_count=9, pending=True, document=False):
        sid = 'SYNTHETIC_wait_' + store.identifier()
        old_source_error = {'code': 'SYNTHETIC_prior_source_error'}
        store.one('INSERT INTO source_registry(id,config,states,last_failure) VALUES(%s,%s,%s,%s) RETURNING id',
                  (sid, Jsonb({'synthetic': True}), Jsonb({}), Jsonb(old_source_error)))
        job = store.create_job('on_demand', {'provider': 'arxiv', 'source_id': sid, 'synthetic': True},
                               {'max_items': 3, 'max_seconds': 20})
        cp = {'pending': [candidate('wait-a'), candidate('wait-b')] if pending else [],
              'processed': 4, 'failures': [{'code': 'SYNTHETIC_real_prior_failure'}],
              'exhausted': pending, 'SYNTHETIC_saved_value': 'keep'}
        if candidate_retry is not None:
            cp['candidate_retry'] = candidate_retry
        if document:
            cp['document'] = synthetic_document('synthetic:provider-wait-document')
        cursor = {'start': 12, 'SYNTHETIC_source_cursor': 'keep'}
        stage = 'extraction' if document else 'acquisition'
        store.checkpoint(job['id'], stage, cp, cursor)
        store.one("UPDATE research_jobs SET status='running',retry_count=%s,error=%s,next_run_at='2000-01-01' WHERE id=%s RETURNING id",
                  (retry_count, Jsonb({'code': 'SYNTHETIC_prior_job_error'}), job['id']))
        return store.job(job['id'])

    def assert_wait_preserved(self, before, after):
        self.assertEqual(before['checkpoint'], after['checkpoint'])
        self.assertEqual(before['cursor'], after['cursor'])
        self.assertEqual(before['retry_count'], after['retry_count'])
        self.assertEqual(before['stage'], after['stage'])
        self.assertEqual('retry_wait', after['status'])
        self.assertIs(False, after['error']['request_started'])
        self.assertIs(False, after['error']['retry_counted'])
        self.assertEqual(0, store.one('SELECT count(*) n FROM source_checks WHERE job_id=%s', (before['id'],))['n'])
        self.assertEqual(0, store.one("SELECT count(*) n FROM job_events WHERE job_id=%s AND status='failed'", (before['id'],))['n'])
        self.assertEqual({'code': 'SYNTHETIC_prior_source_error'},
                         store.one('SELECT last_failure FROM source_registry WHERE id=%s', (before['scope']['source_id'],))['last_failure'])

    def test_repeated_busy_preserves_both_retries_and_uses_positive_jitter(self):
        original = self.job()
        error = acquisition.AcquisitionError('SYNTHETIC provider lock', code='provider_busy', retry_after=15)
        with patch.object(acquisition, 'acquire', side_effect=error), patch('rt_agent.provider_wait.random.uniform', return_value=2.5):
            for _ in range(4):
                worker.run_job(store.job(original['id']))
                after = store.job(original['id'])
                self.assert_wait_preserved(original, after)
                self.assertAlmostEqual(17.5, (after['next_run_at']-after['updated_at']).total_seconds(), places=3)
        self.assertEqual(4, store.one("SELECT count(*) n FROM job_events WHERE job_id=%s AND stage='provider_wait' AND status='waiting'", (original['id'],))['n'])

    def test_cooldown_preserves_fractional_retry_after_and_absolute_retry_at(self):
        job = self.job()
        error = acquisition.AcquisitionError('SYNTHETIC cooldown', code='rate_limited', retry_after=90.75, request_started=False)
        error.retry_at = datetime.now(timezone.utc) + timedelta(seconds=130)
        with patch.object(acquisition, 'acquire', side_effect=error), patch('rt_agent.provider_wait.random.uniform') as jitter:
            worker.run_job(job)
        after = store.job(job['id']); self.assert_wait_preserved(job, after); jitter.assert_not_called()
        self.assertGreaterEqual((after['next_run_at']-error.retry_at).total_seconds(), -0.05)
        self.assertLess((after['next_run_at']-error.retry_at).total_seconds(), 2)

    def test_busy_cannot_shorten_source_retry_after(self):
        job = self.job()
        error = acquisition.AcquisitionError('SYNTHETIC lock source lower bound', code='provider_busy', retry_after=900.75)
        with patch.object(acquisition, 'acquire', side_effect=error), patch('rt_agent.provider_wait.random.uniform', return_value=1.25):
            worker.run_job(job)
        after = store.job(job['id']); self.assert_wait_preserved(job, after)
        self.assertAlmostEqual(902, (after['next_run_at']-after['updated_at']).total_seconds(), places=3)

    def test_missing_candidate_retry_stays_absent(self):
        job = self.job(candidate_retry=None)
        with patch.object(acquisition, 'acquire', side_effect=acquisition.AcquisitionError('SYNTHETIC lock', code='provider_busy')):
            worker.run_job(job)
        after = store.job(job['id']); self.assert_wait_preserved(job, after)
        self.assertNotIn('candidate_retry', after['checkpoint'])

    def test_discovery_wait_preserves_empty_pending_and_search_cursor(self):
        job = self.job(pending=False)
        with patch.object(acquisition, 'discover', side_effect=acquisition.AcquisitionError('SYNTHETIC search lock', code='provider_busy')), patch.object(acquisition, 'acquire') as acquire:
            worker.run_job(job)
        self.assert_wait_preserved(job, store.job(job['id'])); acquire.assert_not_called()

    def test_extraction_wait_preserves_acquired_document_without_refetch(self):
        job = self.job(document=True)
        with patch.object(acquisition, 'acquire') as acquire, patch('rt_agent.extraction.extract', side_effect=acquisition.AcquisitionError('SYNTHETIC extraction lock', code='provider_busy')):
            worker.run_job(job)
        self.assert_wait_preserved(job, store.job(job['id'])); acquire.assert_not_called()

    def test_http429_started_and_unknown_flag_remain_real_failures(self):
        for started in (True, None):
            with self.subTest(request_started=started):
                job = self.job(candidate_retry=2, retry_count=2)
                error = acquisition.AcquisitionError('SYNTHETIC real HTTP429', code='rate_limited', retry_after=900, request_started=started)
                with patch.object(acquisition, 'acquire', side_effect=error), patch('rt_agent.provider_wait.random.uniform') as jitter:
                    worker.run_job(job)
                after = store.job(job['id']); jitter.assert_not_called()
                self.assertEqual(3, after['checkpoint']['candidate_retry']); self.assertEqual(3, after['retry_count'])
                self.assertIs(True, after['error']['retry_counted']); self.assertIs(started, after['error']['request_started'])
                self.assertGreaterEqual((after['next_run_at']-after['updated_at']).total_seconds(), 900)
                self.assertEqual(1, store.one("SELECT count(*) n FROM source_checks WHERE job_id=%s AND status='failed'", (job['id'],))['n'])
                self.assertEqual(1, store.one("SELECT count(*) n FROM job_events WHERE job_id=%s AND status='failed'", (job['id'],))['n'])
                self.assertEqual(job['cursor'], after['cursor']); self.assertEqual(job['checkpoint']['pending'], after['checkpoint']['pending'])

    def test_network_failure_retains_existing_exponential_retry(self):
        job = self.job(candidate_retry=2, retry_count=2)
        with patch.object(acquisition, 'acquire', side_effect=acquisition.AcquisitionError('SYNTHETIC network error', code='network_error')):
            worker.run_job(job)
        after = store.job(job['id']); self.assertEqual(3, after['checkpoint']['candidate_retry']); self.assertEqual(3, after['retry_count'])
        self.assertAlmostEqual(240, (after['next_run_at']-after['updated_at']).total_seconds(), places=3)
        self.assertEqual(1, store.one("SELECT count(*) n FROM source_checks WHERE job_id=%s AND status='failed'", (job['id'],))['n'])

    def test_pause_and_cancel_during_acquisition_are_honored(self):
        for action, status in [('pause', 'paused'), ('cancel', 'cancelled')]:
            with self.subTest(action=action):
                job = self.job()
                def controlled_wait(_):
                    store.control(job['id'], action)
                    raise acquisition.AcquisitionError('SYNTHETIC waiting during control', code='provider_busy')
                with patch.object(acquisition, 'acquire', side_effect=controlled_wait):
                    worker.run_job(job)
                after = store.job(job['id'])
                self.assertEqual(status, after['status']); self.assertIsNone(after['requested_action'])
                self.assertEqual(job['error'], after['error']); self.assertEqual(job['next_run_at'], after['next_run_at'])
                self.assertEqual(job['checkpoint'], after['checkpoint']); self.assertEqual(job['cursor'], after['cursor']); self.assertEqual(job['retry_count'], after['retry_count'])
                self.assertEqual(0, store.one('SELECT count(*) n FROM source_checks WHERE job_id=%s', (job['id'],))['n'])

    def test_control_after_checkpoint_is_not_cleared_by_wait_transition(self):
        job = self.job(); real_checkpoint = store.checkpoint
        def control_after_checkpoint(*args, **kwargs):
            real_checkpoint(*args, **kwargs)
            store.control(job['id'], 'pause')
        with patch.object(acquisition, 'acquire', side_effect=acquisition.AcquisitionError('SYNTHETIC lock', code='provider_busy')), patch.object(store, 'checkpoint', side_effect=control_after_checkpoint):
            worker.run_job(job)
        after = store.job(job['id']); self.assertEqual('paused', after['status']); self.assertIsNone(after['requested_action'])
        self.assertEqual(job['checkpoint'], after['checkpoint']); self.assertEqual(job['cursor'], after['cursor']); self.assertEqual(job['retry_count'], after['retry_count'])
