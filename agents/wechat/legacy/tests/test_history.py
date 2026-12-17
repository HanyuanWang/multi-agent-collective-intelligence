"""No network: fixed bounds, conservative coverage and recoverable continuations."""
import copy
import sys
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

sys.path[:0]=[str(Path(__file__).resolve().parents[2]/'.local-deps'),str(Path(__file__).resolve().parents[1])]
import wi_history as history


class HistoryTests(unittest.TestCase):
    def setUp(self):
        bj=timezone(timedelta(hours=8))
        self.member={'id':'account-1','scope_version':'frozen-scope','stable_id':'MP_WXS_123456',
                     'source_id':'source-1','permissions':{},'blocking_reason':'identity requires verification'}
        self.version={'version_id':'frozen-scope','historical_start':datetime(2024,11,3,tzinfo=bj),
                      'historical_end':datetime(2026,11,3,tzinfo=bj),'incremental_start':datetime(2026,11,3,tzinfo=bj),
                      'rules':{'incremental_overlap_hours':72}}
        self.patches=[]
        def replace(target,*args,**kwargs):
            p=patch(target,*args,**kwargs);self.patches.append(p);return p.start()
        self.get_member=replace('wi_history._member',return_value=self.member)
        replace('wi_history._version',return_value=self.version)
        self.budget=replace('wi_history._check_budget',return_value=(True,0,600))
        self.status=replace('wi_history.weread.status',return_value={'login_required':False,'local_pause_active':False})
        self.listing=replace('wi_history.weread.list_articles')
        self.listing.return_value={'articles':[],'next_offset':0,'has_more':False,'directory_end_observed':True,
                                   'end_basis':'provider_empty_page','coverage':'history_page'}
        self.batch=replace('wi_history.scope.record_batch',return_value={'id':'batch-1'})
        def directory(a,entry,*args):
            when=history.scope.parse_timestamp(entry.get('published_at'))
            temporal=history.scope.temporal_class(when,self.version['historical_start'],self.version['historical_end'])
            return {'id':'directory-'+entry.get('review_id','none'),'temporal_class':temporal}
        self.directory=replace('wi_history.scope.record_directory_entry',side_effect=directory)
        self.one=replace('wi_history.db.one',return_value={'id':'result'})
        self.rows=replace('wi_history.db.rows',return_value=[])
        self.enqueue=replace('wi_history.db.enqueue',side_effect=lambda kind,payload,key=None,source_id=None:{'id':key,'kind':kind,'payload':payload})

    def tearDown(self):
        for p in reversed(self.patches):p.stop()

    def entry(self,name='one',published_at='2025-01-01T10:00:00+08:00'):
        return {'review_id':'MP_WXS_123456_'+name,'title':'没有融资或AI标题关键词的访谈',
                'url':'https://mp.weixin.qq.com/s/'+name,'published_at':published_at}

    def test_no_stable_identity_is_blocked_without_requests_and_retained(self):
        self.member['stable_id']=''
        result=history.process_history_page('account-1')
        self.assertEqual(result['delivery_status'],'BLOCKED')
        self.listing.assert_not_called()
        self.assertEqual(self.batch.call_count,1)
        self.assertFalse(result['directory_complete'])

    def test_verification_shared_hold_preserves_unknown_months_without_network(self):
        self.status.return_value={'local_pause_active':True,'local_pause_category':'verification_required'}
        result=history.process_history_page('account-1')
        self.listing.assert_not_called()
        self.assertEqual(result['restriction_category'],'verification_required')
        self.assertEqual(result['checkpoint']['offset'],0)
        self.assertTrue(self.batch.call_args.kwargs['details']['inherited_channel_block'])

    def test_history_does_not_reblock_elapsed_server_rate_deadline_before_budget_gate(self):
        self.status.return_value={'local_pause_active':True,'local_pause_category':'rate_limited'}
        with patch.object(history.weread,'_read',return_value={'active':True,'category':'rate_limited'}),\
             patch.object(history.weread,'_rate_elapsed',return_value=True):
            result=history.process_history_page('account-1',cursor=80)
        self.listing.assert_called_once()
        self.assertEqual(self.listing.call_args.kwargs['offset'],80)
        self.assertEqual(result['delivery_status'],'PARTIAL')

    def test_zero_results_does_not_become_complete_month_or_known_total(self):
        result=history.process_history_page('account-1')
        self.assertTrue(result['provider_stream_end_observed'])
        self.assertEqual(result['delivery_status'],'PARTIAL')
        self.assertFalse(result['directory_complete'])
        self.assertEqual(self.batch.call_args.kwargs['coverage_guarantee'],'unknown')

    def test_title_has_no_negative_exclusion_and_every_subarticle_queued(self):
        entries=[self.entry(str(i)) for i in range(5)]
        self.listing.return_value={**self.listing.return_value,'articles':entries,'next_offset':2,'has_more':True,'directory_end_observed':False}
        result=history.process_history_page('account-1')
        self.assertEqual(self.directory.call_count,5)
        for call in self.directory.call_args_list:
            self.assertEqual(call.args[1]['relevance'],'PENDING')
        self.assertEqual(len(result['body_job_ids']),5)
        self.assertEqual([c.args[0] for c in self.enqueue.call_args_list].count('history_backfill'),1)

    def test_oldest_before_window_never_ends_paginated_discovery(self):
        self.listing.return_value={**self.listing.return_value,'articles':[self.entry('old','2023-01-01T00:00:00+08:00')],
                                   'next_offset':20,'has_more':True,'directory_end_observed':False}
        result=history.process_history_page('account-1')
        self.assertEqual(result['body_job_ids'],[])
        self.assertIsNotNone(result['continuation_job_id'])
        self.assertFalse(result['directory_complete'])

    def test_unknown_publication_time_stays_pending_and_gets_body_task(self):
        self.listing.return_value={**self.listing.return_value,'articles':[self.entry('unknown',None)]}
        result=history.process_history_page('account-1')
        self.assertEqual(len(result['body_job_ids']),1)
        self.assertIsNone(self.directory.call_args.args[1]['storage_authorized'])

    def test_budget_pause_retains_current_cursor_and_does_not_request(self):
        self.budget.return_value=(False,600,600)
        result=history.process_history_page('account-1',cursor=120)
        self.assertEqual(result['delivery_status'],'PAUSED_BUDGET')
        self.assertEqual(result['checkpoint'],{'offset':120})
        self.listing.assert_not_called()

    def test_cursor_that_does_not_advance_is_blocked_not_infinite_loop(self):
        self.listing.return_value={**self.listing.return_value,'next_offset':20,'has_more':True}
        result=history.process_history_page('account-1',cursor=20)
        self.assertEqual(result['delivery_status'],'BLOCKED')
        self.enqueue.assert_not_called()

    def test_frozen_time_conditions_are_recorded_not_recomputed_at_restart(self):
        history.process_history_page('account-1')
        query=self.batch.call_args.args[2]
        self.assertEqual(query['requested_historical_start'],'2024-11-03T00:00:00+08:00')
        self.assertEqual(query['requested_historical_end'],'2026-11-03T00:00:00+08:00')
        self.assertFalse(query['upstream_date_filter_supported'])

    def test_month_job_keeps_partial_and_restricted_states(self):
        row={'month':'2025-01','status':'PARTIAL','range_start':self.version['historical_start'],
             'range_end':self.version['historical_end'],'blocking_reason':'unknown total',
             'discovered_count':9,'published_total':None,'proof':{}}
        self.one.return_value=row
        result=history.run_month_job({'payload':{'account_id':'account-1','month':'2025-01'}})
        self.assertEqual(result['delivery_status'],'PARTIAL')
        self.assertFalse(result['directory_complete'])
        row['status']='RESTRICTED'
        self.assertEqual(history.run_month_job({'payload':{'account_id':'account-1','month':'2025-01'}})['delivery_status'],'BLOCKED')

    def test_incremental_records_overlap_and_latest_limitations(self):
        self.status.return_value={'history_route_reachable':False}
        with patch.object(history,'process_history_page',return_value={'delivery_status':'PARTIAL'}) as process:
            history.run_incremental_job({'id':'job-1','payload':{'account_id':'account-1','cursor':5,'overlap_days':14,'cycle_key':'cycle'}})
            self.assertEqual(process.call_args.kwargs['overlap_hours'],336)
            self.assertTrue(process.call_args.kwargs['latest'])
            self.assertEqual(process.call_args.kwargs['cursor'],5)

    def test_account_month_shards_share_one_stream_and_do_not_drop_unresolved(self):
        first=copy.deepcopy(self.member)
        second={**first,'id':'account-2','stable_id':''}
        def batch(specs):return [{'id':key,'payload':payload,'kind':kind} for kind,payload,key,source in specs]
        with patch.object(history.scope,'scope_rows',return_value=[first,second]),patch.object(history,'_enqueue_many',side_effect=batch):
            self.rows.return_value=[{'account_id':a,'month':m,'range_start':self.version['historical_start'],
                                     'range_end':self.version['historical_end']} for a in ('account-1','account-2') for m in ('2025-01','2025-02')]
            result=history.start_scope_backfill('frozen-scope')
        self.assertEqual(result['accounts'],2)
        self.assertEqual(len(result['account_jobs']),2)
        self.assertEqual(len(result['month_jobs']),4)
        self.listing.assert_not_called()


if __name__=='__main__':unittest.main()
