"""Database outage recovery using fake failures, no network or service restart."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
spec = importlib.util.spec_from_file_location('topic_worker_under_test', ROOT / 'scripts' / 'topic_discovery_worker.py')
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


class ControlledStop:
    def __init__(self, check_lock):
        self.stopped = False
        self.waits = []
        self.check_lock = check_lock

    def is_set(self):
        return self.stopped

    def set(self):
        self.stopped = True

    def wait(self, seconds):
        self.waits.append(seconds)
        self.check_lock()
        if seconds in (3, 10):
            self.stopped = True


class WorkerRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='rt-worker-recovery-fixture-')
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)
        self.stop = ControlledStop(self.check_os_lock)
        self.enterContext(patch.object(worker.acquisition, 'data_dir', return_value=self.path))
        self.enterContext(patch.object(worker.threading, 'Event', return_value=self.stop))
        self.enterContext(patch.object(worker.signal, 'signal'))

    def check_os_lock(self):
        path = self.path / 'service' / 'topic-discovery.lock'
        with path.open('a+b') as handle:
            handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                with self.assertRaises(OSError):
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                with self.assertRaises(OSError):
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_startup_recovery_retries_with_bounded_delay_keeps_os_lock_and_redacts_errors(self):
        failures = [8]
        calls = []
        def execute(query, args=()):
            calls.append(query)
            if 'UPDATE pipeline_queue' in query and failures[0]:
                failures[0] -= 1
                raise RuntimeError('postgresql://SYNTHETIC-SECRET@fixture.invalid/db')
            return {'id': 'fixture'}
        with patch.object(worker.store, 'one', side_effect=execute), patch.object(worker.topic_discovery, 'process_once', return_value=None) as process, self.assertLogs(level='INFO') as logs:
            worker.run(loop=True)
        self.assertEqual(self.stop.waits, [2, 4, 8, 16, 32, 60, 60, 60, 10])
        self.assertEqual(process.call_count, 1)
        self.assertTrue(any('INSERT INTO service_runtime' in q for q in calls))
        self.assertNotIn('SYNTHETIC-SECRET', '\n'.join(logs.output))
        self.assertNotIn('postgresql://', '\n'.join(logs.output))
        self.assertIn('topic_worker_recovered', '\n'.join(logs.output))

    def test_claim_failure_recovers_owned_abandoned_claims_then_resumes_heartbeat(self):
        calls = []
        def execute(query, args=()):
            calls.append((query, args)); return {'id': 'fixture'}
        with patch.object(worker.store, 'one', side_effect=execute), patch.object(worker.topic_discovery, 'process_once', side_effect=[RuntimeError('SYNTHETIC-SECRET'), None]), self.assertLogs(level='INFO') as logs:
            worker.run(loop=True)
        recovery = [(q, a) for q, a in calls if 'UPDATE pipeline_queue' in q]
        self.assertEqual(len(recovery), 2)
        self.assertTrue(all(a == ('topic_discovery',) for q, a in recovery))
        self.assertEqual(self.stop.waits, [2, 10])
        self.assertTrue(any('INSERT INTO service_runtime' in q for q, a in calls))
        self.assertNotIn('SYNTHETIC-SECRET', '\n'.join(logs.output))

    def test_heartbeat_failure_also_recovers_without_stopping_loop(self):
        heartbeats = [0]
        def execute(query, args=()):
            if 'INSERT INTO service_runtime' in query:
                heartbeats[0] += 1
                if heartbeats[0] == 1:
                    raise RuntimeError('SYNTHETIC-SECRET')
            return {'id': 'fixture'}
        with patch.object(worker.store, 'one', side_effect=execute), patch.object(worker.topic_discovery, 'process_once', return_value=None), self.assertLogs(level='INFO'):
            worker.run(loop=True)
        self.assertEqual(heartbeats[0], 2)
        self.assertEqual(self.stop.waits, [2, 10])

    def test_once_mode_reports_error_type_without_unhandled_connection_traceback(self):
        with patch.object(worker.store, 'one', side_effect=RuntimeError('SYNTHETIC-SECRET')), self.assertLogs(level='WARNING') as logs:
            result = worker.run(loop=False)
        self.assertEqual(result['status'], 'retry_wait')
        self.assertEqual(result['error_type'], 'RuntimeError')
        self.assertNotIn('SYNTHETIC-SECRET', str(result) + '\n'.join(logs.output))
        self.assertEqual(self.stop.waits, [])


if __name__ == '__main__':
    unittest.main()
