"""Page snapshots preserve evidence semantics while avoiding repeated export work."""
import copy
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT),str(ROOT/'tests')]
import wi_delivery as delivery
from test_delivery import fixture


class DeliveryPageSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.original_cache=delivery._REPORT_CACHE
        delivery._REPORT_CACHE=None

    def tearDown(self):
        delivery._REPORT_CACHE=self.original_cache

    def test_selected_sections_equal_full_export_compilation(self):
        data=fixture()
        full=delivery.compile_snapshot(data)
        page=delivery.compile_snapshot(data,sections=delivery.REPORT_SECTIONS)
        self.assertEqual(page,{key:full[key] for key in delivery.REPORT_SECTIONS})
        self.assertNotIn('raw',page)
        self.assertNotIn('facts',page)
        self.assertNotIn('evidence',page)

    def test_duplicate_paragraph_ids_keep_first_match_and_exact_version(self):
        data=fixture()
        data['article_versions'][0]['document']['paragraphs']=[
            {'id':'p1','text':'this first paragraph does not support the quote'},
            copy.deepcopy(data['articles'][0]['document']['paragraphs'][0])]
        self.assertFalse(delivery.compile_snapshot(data)['evidence'][0]['quote_matches_version'])
        data['article_versions'][0]['document']={}
        self.assertTrue(delivery.compile_snapshot(data)['evidence'][0]['quote_matches_version'])
        data['article_versions'][0]['document']={'title':'present version without any paragraphs'}
        self.assertFalse(delivery.compile_snapshot(data)['evidence'][0]['quote_matches_version'])

    def test_paragraphs_are_indexed_once_for_many_facts_in_same_version(self):
        class CountingParagraphs(list):
            visits=0
            def __iter__(self):
                self.visits+=1
                return super().__iter__()
        data=fixture()
        paragraphs=CountingParagraphs(data['article_versions'][0]['document']['paragraphs'])
        data['article_versions'][0]['document']['paragraphs']=paragraphs
        data['facts']=[{**data['facts'][0],'id':'f'+str(index)} for index in range(40)]
        report=delivery.compile_snapshot(data,sections=delivery.REPORT_SECTIONS)
        self.assertEqual(paragraphs.visits,1)
        self.assertEqual(report['overview']['metrics']['evidence_coverage']['numerator'],40)

    def test_parallel_page_reads_share_one_compilation(self):
        entered=Event();release=Event()
        def snapshot():
            entered.set()
            self.assertTrue(release.wait(5))
            return fixture()
        with patch.object(delivery,'read_report_snapshot',side_effect=snapshot) as read:
            with ThreadPoolExecutor(max_workers=2) as pool:
                overview=pool.submit(delivery.overview)
                self.assertTrue(entered.wait(5))
                coverage=pool.submit(delivery.history_coverage)
                release.set()
                self.assertEqual(overview.result(timeout=5)['stats']['subjects'],2)
                self.assertEqual(len(coverage.result(timeout=5)),2)
            self.assertEqual(read.call_count,1)

    def test_expired_cache_reloads_and_does_not_cache_failures(self):
        with patch.object(delivery,'read_report_snapshot',side_effect=[RuntimeError('offline'),fixture(),fixture()]) as read:
            with self.assertRaisesRegex(RuntimeError,'offline'):delivery.overview()
            self.assertIsNone(delivery._REPORT_CACHE)
            delivery.overview()
            with patch.object(delivery,'monotonic',return_value=delivery._REPORT_CACHE[1]+1):
                delivery.overview()
            self.assertEqual(read.call_count,3)


if __name__=='__main__':unittest.main()
