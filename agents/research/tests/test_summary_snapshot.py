"""No PostgreSQL writes: exercise serving, persistence, concurrency and failures."""
import importlib.util
import json
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
MODULE=ROOT/'rt_agent/summary_snapshot.py'
if not MODULE.exists():
    MODULE=Path(__file__).with_name('summary_snapshot.py')
spec=importlib.util.spec_from_file_location('summary_snapshot_under_test',MODULE)
summary=importlib.util.module_from_spec(spec);spec.loader.exec_module(summary)


def value(now=None,count=7):
    result={key:count for key in summary.COUNT_FIELDS}
    result.update(counts_as_of=summary._timestamp(time.time() if now is None else now),
                  data_as_of=summary._timestamp(time.time() if now is None else now),
                  historical={'verified_complete':True,'freshness':{'fresh':True,'reasons':[]}})
    return result


class SummarySnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory(prefix='SYNTHETIC-summary-snapshot-')
        self.addCleanup(self.temporary.cleanup)
        self.path=Path(self.temporary.name)/'summary.json'

    def service(self,builder=lambda:value(),**kw):
        result=summary.SummarySnapshots(self.path,'SYNTHETIC-fingerprint',builder,**kw)
        self.addCleanup(result.close)
        return result

    def test_no_snapshot_returns_unknown_counts_without_query(self):
        def forbidden():raise AssertionError('HTTP must not query PostgreSQL')
        current=self.service(forbidden)
        data=current.view()
        self.assertTrue(data['unavailable']);self.assertEqual('warming_up',data['counts_status'])
        self.assertTrue(all(data[key] is None for key in summary.COUNT_FIELDS))

    def test_concurrent_readers_do_not_wait_for_or_duplicate_slow_computation(self):
        started=threading.Event();release=threading.Event();calls=[]
        self.addCleanup(release.set)
        def slow():
            calls.append(1);started.set()
            if not release.wait(3):raise RuntimeError('test timed out')
            return value()
        current=self.service(slow);current.start();self.assertTrue(started.wait(1))
        def read():current.start();return current.view()
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures=[pool.submit(read) for _ in range(32)]
            results=[future.result(timeout=.5) for future in futures]
        self.assertEqual(1,len(calls));self.assertTrue(all(r['unavailable'] and r['counts_refreshing'] for r in results))
        self.assertFalse(current.refresh_once());release.set()

    def test_saved_counts_survive_process_recreation_without_new_query(self):
        original=self.service();self.assertTrue(original.refresh_once())
        def forbidden():raise AssertionError('Persistence must work without query')
        recovered=self.service(forbidden)
        data=recovered.view()
        self.assertFalse(data['unavailable']);self.assertEqual(7,data['indexed_papers'])
        self.assertEqual(original.view()['counts_as_of'],data['counts_as_of'])

    def test_failure_retains_counts_and_time_but_explicitly_marks_stale(self):
        current=self.service();self.assertTrue(current.refresh_once())
        before=current.view()
        def failure():raise RuntimeError('SECRET connection string should not leak')
        current.builder=failure;self.assertFalse(current.refresh_once())
        after=current.view()
        self.assertEqual(7,after['indexed_papers']);self.assertEqual(before['counts_as_of'],after['counts_as_of'])
        self.assertEqual('stale',after['counts_status']);self.assertEqual('RuntimeError',after['counts_last_error']['type'])
        self.assertNotIn('SECRET',json.dumps(after))

    def test_readers_cannot_modify_shared_value_or_claim_live_coverage(self):
        current=self.service();current.refresh_once()
        data=current.view()
        self.assertFalse(data['historical']['verified_complete'])
        self.assertTrue(data['historical']['snapshot_verified_complete'])
        self.assertFalse(data['historical']['freshness']['fresh'])
        data['historical']['freshness']['reasons'].append('reader mutation');data['indexed_papers']=999
        later=current.view()
        self.assertEqual(7,later['indexed_papers'])
        self.assertNotIn('reader mutation',later['historical']['freshness']['reasons'])

    def test_old_snapshot_stale_after_interval_even_without_error(self):
        clock=[1000.0];current=self.service(lambda:value(clock[0]),clock=lambda:clock[0],interval=10)
        current.refresh_once();clock[0]+=11
        self.assertEqual('stale',current.view()['counts_status'])
        self.assertEqual(11,current.view()['counts_age_seconds'])

    def test_changed_scope_rejects_previous_counts_and_preserves_old_file(self):
        current=self.service();current.refresh_once();original=self.path.read_bytes()
        other=summary.SummarySnapshots(self.path,'DIFFERENT-database-or-query',lambda:value())
        self.addCleanup(other.close)
        self.assertTrue(other.view()['unavailable']);self.assertIsNone(other.view()['indexed_papers'])
        self.assertEqual(original,self.path.read_bytes())

    def test_tampered_or_invalid_file_does_not_become_a_count(self):
        current=self.service();current.refresh_once()
        doc=json.loads(self.path.read_text('utf-8'));doc['value']['indexed_papers']=999
        self.path.write_text(json.dumps(doc),'utf-8')
        rejected=self.service();self.assertTrue(rejected.view()['unavailable'])
        self.path.write_text('[]','utf-8')
        self.assertTrue(self.service().view()['unavailable'])

    def test_interrupted_atomic_replace_keeps_last_persisted_snapshot(self):
        current=self.service();current.refresh_once();original=self.path.read_bytes()
        current.builder=lambda:value(count=99)
        with patch.object(summary.os,'replace',side_effect=PermissionError('SYNTHETIC locked file')):
            self.assertFalse(current.refresh_once())
        self.assertEqual(original,self.path.read_bytes());self.assertEqual(7,current.view()['indexed_papers'])

    def test_background_refresh_continues_without_http_requests(self):
        refreshed=threading.Event();calls=[]
        def builder():
            calls.append(1)
            if len(calls)>=2:refreshed.set()
            return value()
        current=self.service(builder,interval=.05,retry=.02);current.start()
        self.assertTrue(refreshed.wait(2));self.assertGreaterEqual(len(calls),2)

    def test_partial_or_future_builder_result_is_never_published(self):
        current=self.service(lambda:{'indexed_papers':12})
        self.assertFalse(current.refresh_once());self.assertTrue(current.view()['unavailable'])
        current.builder=lambda:value(time.time()+3600)
        self.assertFalse(current.refresh_once());self.assertTrue(current.view()['unavailable'])


if __name__=='__main__':unittest.main()
