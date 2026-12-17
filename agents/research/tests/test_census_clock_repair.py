"""No database mutation: eligibility must exclude unrelated census failures."""
import copy
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from scripts.repair_census_clock_semantics import eligibility


class CensusClockRepairEligibilityTests(unittest.TestCase):
    def setUp(self):
        self.row={'state':'source_changed','generation':2,'error':{'code':'source_index_snapshot_changed',
            'previous_index_clock':'2026-11-03 18:48:40+08:00','new_index_clock':'2026-11-03 12:03:45+00:00'}}
        self.queue={'state':'retry_wait','error':{'code':'source_index_snapshot_changed'}}
        self.pages=[{'generation':1,'source_total':2000,'source_ids':['SYNTHETIC-A'],'unparsed':[],
            'raw_path':'SYNTHETIC','raw_sha256':'a'*64,'coverage':{'feed_updated_at':'2026-11-03T10:48:40Z'}},
            {'generation':1,'source_total':2000,'source_ids':['SYNTHETIC-B'],'unparsed':[],
            'raw_path':'SYNTHETIC','raw_sha256':'b'*64,'coverage':{'feed_updated_at':'2026-11-03T12:03:45Z'}}]

    def test_only_documented_response_time_error_is_eligible_without_changing_input(self):
        original=copy.deepcopy((self.row,self.queue,self.pages))
        accepted,proof=eligibility(self.row,self.queue,self.pages)
        self.assertTrue(accepted);self.assertEqual(1,proof['failed_generation'])
        self.assertEqual(original,(self.row,self.queue,self.pages))

    def test_paused_running_cancelled_deadletter_or_unrelated_errors_are_never_resumed(self):
        for state in ('paused','running','cancelled','dead_letter','needs_review','completed'):
            queue=dict(self.queue,state=state)
            self.assertFalse(eligibility(self.row,queue,self.pages)[0])
        for code in ('source_total_changed','source_page_chain_incomplete','rate_limited'):
            queue=dict(self.queue,error={'code':code})
            self.assertFalse(eligibility(self.row,queue,self.pages)[0])
            row=dict(self.row,error=dict(self.row['error'],code=code))
            self.assertFalse(eligibility(row,self.queue,self.pages)[0])

    def test_changed_counts_unparsed_and_duplicate_ids_still_block_even_if_clock_error_won_first(self):
        for mutation in ('count','unparsed','duplicates','total_missing'):
            pages=copy.deepcopy(self.pages)
            if mutation=='count':pages[1]['source_total']=2001
            if mutation=='unparsed':pages[1]['unparsed']=[{'synthetic':'bad source record'}]
            if mutation=='duplicates':pages[1]['source_ids']=pages[0]['source_ids']
            if mutation=='total_missing':
                for page in pages:page['source_total']=None
            self.assertFalse(eligibility(self.row,self.queue,pages)[0])

    def test_real_midnight_day_change_unknown_or_naive_values_are_not_clock_error_repair(self):
        for values in (['2026-11-03T00:00:00Z','2026-11-04T00:00:00Z'],[None,None],
                       ['2026-11-03T10:48:40','2026-11-03T12:03:45']):
            pages=copy.deepcopy(self.pages)
            for page,value in zip(pages,values):page['coverage']['feed_updated_at']=value
            self.assertFalse(eligibility(self.row,self.queue,pages)[0])

    def test_wrong_generation_or_error_not_matching_source_pages_is_not_resumed(self):
        pages=copy.deepcopy(self.pages);pages[0]['generation']=2
        self.assertFalse(eligibility(self.row,self.queue,pages)[0])
        row=copy.deepcopy(self.row);row['error']['new_index_clock']='2026-11-03T12:04:45Z'
        self.assertFalse(eligibility(row,self.queue,self.pages)[0])
