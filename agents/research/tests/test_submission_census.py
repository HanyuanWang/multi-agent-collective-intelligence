"""Independent source enumeration fixtures; never proof of real corpus coverage."""
import copy
from datetime import date,datetime,timezone
import hashlib
from pathlib import Path
import sys
import uuid
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from rt_agent import acquisition,history,monitor_store as ms,normalization,store,submission_census as census
from test_store import IsolatedPostgresTest


class SubmissionCensusTests(IsolatedPostgresTest):
    def setUp(self):
        # Earlier synthetic fixtures remain inspectable but must not become an
        # independently known strong-v1 population for another test's source.
        store.one("UPDATE paper_index_state SET submission_date_status='SYNTHETIC_previous_fixture' RETURNING candidate_id")

    def scope(self,start='2025-01-01',end='2025-01-31'):
        cid=store.identifier()
        store.one('''INSERT INTO historical_campaigns(id,identity_key,target_start,target_end,
           harvest_cutoff,earliest_datestamp,config,discovery) VALUES(%s,%s,'2024-11-03','2026-11-02',
           '2026-11-03','2005-09-16',%s,%s) RETURNING id''',
           (cid,uuid.uuid4().hex,Jsonb({'synthetic':True}),Jsonb({'synthetic':True})))
        with store.connection() as conn:
            sid=census._create(conn,cid,'cs.AI',date.fromisoformat(start),date.fromisoformat(end))
        task=store.one("SELECT * FROM pipeline_queue WHERE kind='independent_census' AND payload->>'census_id'=%s",(sid,))
        return census._row(sid),task

    def candidate(self,identifier):
        return {'url':'https://arxiv.org/abs/'+identifier+'v1','kind':'paper','title':'SYNTHETIC TEST agent paper '+identifier,
           'metadata':{'canonical_arxiv_id':identifier,'arxiv_id':identifier+'v1','first_submitted_at':'2025-01-10',
              'latest_version_at':'2025-01-10T00:00:00Z','categories':['cs.AI'],'authors':[],
              'abstract':'SYNTHETIC independent source fixture','synthetic':True}}

    def page(self,ids,total,exhausted=True,start=0,unparsed=None):
        return {'candidates':[self.candidate(identifier) for identifier in ids],
           'cursor':{'start':start+len(ids)},'exhausted':exhausted,
           'coverage':{'total_reported':total,'raw_sha256':ms.digest([ids,total,start,unparsed]),
             'calendar_date_policy':'utc-calendar-half-open-v2',
             'raw_path':'SYNTHETIC_TEST/independent-feed.xml','endpoint':'https://export.arxiv.org/api/query?SYNTHETIC',
             'checked_at':'2026-11-03T10:00:00Z','unparsed_entries':unparsed or [],'page_start':start,
             'needs_partition':False}}

    def index(self,ids,verified=True,first='2025-01-10'):
        job=store.create_job('backfill',{'provider':'synthetic'}, {'max_items':50,'max_seconds':30})
        candidates=[self.candidate(identifier) for identifier in ids]
        for candidate in candidates:
            candidate['metadata']['first_submitted_at']=first
            if verified:
                candidate['metadata'].update(oai_metadata_prefix='arXivRaw',source_url='https://oaipmh.arxiv.org/oai?SYNTHETIC',
                    version_history=[{'version':'v1','date':first+'T00:00:00Z','raw_date':'SYNTHETIC'}])
        items=ms.save_page(job,{'candidates':candidates,'coverage':{'synthetic':True}})
        for item in items:normalization.save_classification(item['candidate_id'],item['version_id'],item['candidate'])

    def task(self,task):
        return store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],))

    def test_seed_covers_every_submission_month_and_clips_boundary_days(self):
        row,task=self.scope()
        report=census.seed(row['campaign_id'],['cs.AI','cs.LG'])
        self.assertEqual(50,report['monthly_scopes'])
        ranges=store.rows('SELECT * FROM submission_census_scopes WHERE id=ANY(%s) ORDER BY category,start_date',
                          (report['scope_ids'],))
        self.assertEqual(date(2024,11,3),ranges[0]['start_date'])
        self.assertEqual(date(2026,11,2),ranges[-1]['end_date'])
        self.assertTrue(all(r['parent_id'] is None for r in ranges))

    def test_reference_is_committed_without_injecting_index_rows_then_repairs_are_separate(self):
        row,task=self.scope();ids=['2501.60001','2501.60002']
        before=store.one('SELECT count(*) n FROM research_candidates')['n']
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page(ids,2)):
            census.process(task)
        after=census._row(row['id'])
        self.assertTrue(after['source_complete']);self.assertEqual('gaps_found',after['state'])
        self.assertEqual(ids,after['missing_ids'])
        self.assertEqual(before,store.one('SELECT count(*) n FROM research_candidates')['n'])
        repair=store.one("SELECT * FROM pipeline_queue WHERE kind='census_gap_repair' AND payload->>'census_id'=%s",(row['id'],))
        self.assertTrue(repair['payload']['reference_recorded_before_repair'])
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page(ids,2)):
            census.process_repair(repair)
        self.assertEqual(before,store.one('SELECT count(*) n FROM research_candidates')['n'])
        queued=store.one("SELECT * FROM pipeline_queue WHERE role='normalization' AND payload->>'census_id'=%s",(row['id'],))
        self.assertEqual(ids,[c['metadata']['canonical_arxiv_id'] for c in queued['payload']['candidates']])

    def test_small_source_pages_resume_and_keep_complete_population_before_any_repair(self):
        row,task=self.scope();ids=['2501.98001','2501.98002','2501.98003','2501.98004','2501.98005']
        store.one("UPDATE pipeline_queue SET payload=payload||%s WHERE id=%s RETURNING id",(Jsonb({'source_page_size':2}),task['id']))
        before=store.one('SELECT count(*) n FROM research_candidates')['n']
        pages=[self.page(ids[:2],5,False),self.page(ids[2:4],5,False,start=2),self.page(ids[4:],5,True,start=4)]
        with patch.object(census.arxiv_monitor,'discover',side_effect=pages) as discover:
            census.process(self.task(task))
            self.assertEqual({'start':2},self.task(task)['cursor']);self.assertFalse(census._row(row['id'])['source_complete'])
            census.process(self.task(task));census.process(self.task(task))
        current=census._row(row['id']);self.assertEqual(5,current['source_total']);self.assertEqual(ids,current['source_ids'])
        self.assertTrue(current['source_complete']);self.assertEqual(ids,current['missing_ids']);self.assertEqual(3,current['page_count'])
        self.assertEqual([2,2,2],[call.kwargs['limit'] for call in discover.call_args_list])
        self.assertEqual(before,store.one('SELECT count(*) n FROM research_candidates')['n'])
        repair=store.one("SELECT payload FROM pipeline_queue WHERE kind='census_gap_repair' AND payload->>'census_id'=%s",(row['id'],))
        self.assertEqual(ids,repair['payload']['ids'])

    def test_invalid_source_page_sizes_do_not_start_source_request(self):
        for size in (0,1001,True,'100'):
            row,task=self.scope();task['payload']['source_page_size']=size
            with patch.object(census.arxiv_monitor,'discover') as discover:
                with self.assertRaises(ValueError):census.process(task)
            discover.assert_not_called()

    def test_committed_reference_reconciles_after_normalization_without_fetching_again(self):
        row,task=self.scope();ids=['2501.60003','2501.60004']
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page(ids,2)):
            census.process(task)
        self.index(ids)
        with patch.object(census.arxiv_monitor,'discover',side_effect=AssertionError('Reference is already recorded')):
            result=census.process(self.task(task))
        self.assertEqual('verified',result['state'])
        self.assertEqual('completed',self.task(task)['state'])
        self.assertIsNotNone(census._row(row['id'])['verified_at'])

    def test_target_rows_without_normalization_do_not_satisfy_acceptance(self):
        row,task=self.scope();ids=['2501.60005']
        job=store.create_job('backfill',{'provider':'synthetic'},{'max_items':50,'max_seconds':30})
        ms.save_page(job,{'candidates':[self.candidate(ids[0])],'coverage':{'synthetic':True}})
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page(ids,1)):
            census.process(task)
        after=census._row(row['id'])
        self.assertEqual('gaps_found',after['state']);self.assertEqual([],after['missing_ids'])
        self.assertEqual(ids,after['pending_normalization_ids'])

    def test_changed_totals_retain_pages_and_restart_an_unverified_generation(self):
        row,task=self.scope()
        with patch.object(census.arxiv_monitor,'discover',side_effect=[
               self.page(['2501.60006'],2,False),self.page(['2501.60007'],3,True,start=1)]):
            census.process(task);census.process(self.task(task))
        after=census._row(row['id'])
        self.assertEqual(2,after['generation']);self.assertEqual([],after['source_ids'])
        self.assertFalse(after['source_complete']);self.assertIsNone(after['source_total'])
        self.assertEqual('source_total_changed',after['error']['code'])
        self.assertEqual(2,store.one('SELECT count(*) n FROM submission_census_pages WHERE scope_id=%s',(row['id'],))['n'])

    def test_duplicate_or_unparsed_entries_prevent_false_coverage(self):
        for suffix,unparsed in ((8,[]),(9,[{'raw':'SYNTHETIC bad record'}])):
            row,task=self.scope()
            first=self.page(['2501.6000'+str(suffix)],2,False)
            last=self.page(['2501.6000'+str(suffix)],2,True,start=1,unparsed=unparsed)
            with patch.object(census.arxiv_monitor,'discover',side_effect=[first,last]):
                census.process(task);census.process(self.task(task))
            after=census._row(row['id'])
            self.assertFalse(after['source_complete']);self.assertIsNone(after['verified_at'])
            self.assertEqual('source_page_chain_incomplete',after['error']['code'])

    def test_search_window_is_split_to_disjoint_date_children(self):
        row,task=self.scope()
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page(['2501.60010'],30001,False)):
            census.process(task)
        children=store.rows('SELECT * FROM submission_census_scopes WHERE parent_id=%s ORDER BY start_date',(row['id'],))
        self.assertEqual(2,len(children));self.assertEqual(date(2025,1,1),children[0]['start_date'])
        self.assertEqual(date(2025,1,31),children[1]['end_date'])
        self.assertEqual((children[1]['start_date']-children[0]['end_date']).days,1)
        self.assertEqual('waiting_children',self.task(task)['state'])

    def test_saturated_single_day_keeps_an_explicit_unverified_gap(self):
        row,task=self.scope('2025-01-10','2025-01-10')
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page(['2501.60011'],30001,False)):
            census.process(task)
        after=census._row(row['id'])
        self.assertEqual('needs_review',after['state']);self.assertFalse(after['source_complete'])
        self.assertEqual('single_day_api_window_exceeded',after['error']['code'])

    def test_missing_source_total_cannot_use_local_count_as_denominator(self):
        row,task=self.scope()
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page([],None)):
            with self.assertRaises(acquisition.AcquisitionError):census.process(task)
        self.assertIsNone(census._row(row['id'])['source_total'])
        self.assertFalse(census._row(row['id'])['source_complete'])

    def test_empty_source_scope_is_verified_only_with_an_actual_zero_denominator(self):
        row,task=self.scope()
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page([],0)):
            census.process(task)
        after=census._row(row['id'])
        self.assertTrue(after['source_complete']);self.assertEqual('verified',after['state'])
        self.assertEqual(0,after['source_total'])

    def test_repair_requires_a_complete_committed_reference(self):
        row,task=self.scope()
        forged={'id':store.identifier(),'payload':{'census_id':row['id'],'generation':1,'ids':['2501.60012'],
                                                 'reference_recorded_before_repair':True}}
        with patch.object(census.arxiv_monitor,'discover',side_effect=AssertionError('No pre-audit source fetch')):
            with self.assertRaises(ValueError):census.process_repair(forged)

    def test_unverified_published_claim_cannot_satisfy_first_submission_proof(self):
        row,task=self.scope();ids=['2501.60013']
        self.index(ids,verified=False)
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page(ids,1)):
            census.process(task)
        after=census._row(row['id'])
        self.assertEqual('gaps_found',after['state']);self.assertEqual(ids,after['date_unverified_ids'])
        proof_task=store.one("SELECT * FROM pipeline_queue WHERE kind='arxiv_record_repair' AND payload->>'census_id'=%s",(row['id'],))
        self.assertIsNotNone(proof_task);self.assertFalse(proof_task['payload']['force'])

    def test_reconciliation_does_not_postpone_or_reset_existing_date_proof(self):
        row,task=self.scope();ids=['2501.98011'];self.index(ids,verified=False)
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page(ids,1)):
            census.process(task)
        proof=store.one("SELECT * FROM pipeline_queue WHERE kind='arxiv_record_repair' AND payload->>'census_id'=%s",(row['id'],))
        self.assertEqual(900,(proof['next_run_at']-proof['created_at']).total_seconds())
        with patch.object(census.arxiv_monitor,'discover',side_effect=AssertionError('Committed source must not be fetched again')):
            census.process(self.task(task))
        self.assertEqual(proof,self.task(proof))
        for state in ('queued','retry_wait','budget_wait','paused','cancelled'):
            store.one("UPDATE pipeline_queue SET state=%s,next_run_at=now()-interval '1 minute',cursor=%s,error=%s,retry_count=3 WHERE id=%s RETURNING id",
                (state,Jsonb({'offset':0,'synthetic_checkpoint':True}),Jsonb({'code':'SYNTHETIC_original_error'}),proof['id']))
            before=self.task(proof)
            census.reconcile(self.task(task))
            self.assertEqual(before,self.task(proof))
        self.assertEqual(1,store.one("SELECT count(*) n FROM pipeline_queue WHERE kind='arxiv_record_repair' AND payload->>'census_id'=%s",(row['id'],))['n'])

    def test_verified_v1_outside_query_month_is_a_source_scope_mismatch(self):
        row,task=self.scope();ids=['2501.60014']
        self.index(ids,first='2024-12-10')
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page(ids,1)):
            census.process(task)
        after=census._row(row['id'])
        self.assertEqual('source_scope_mismatch',after['state'])
        self.assertEqual(ids,after['scope_mismatch_ids'])
        self.assertIsNone(after['verified_at'])
        self.assertEqual('needs_review',self.task(task)['state'])

    def test_partial_reference_summary_never_fills_denominator_from_observed_ids(self):
        row,task=self.scope()
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page(['2501.60015'],2,False)):
            census.process(task)
        summary=census.coverage_summary(row['campaign_id'])
        self.assertEqual(25,summary['monthly_scopes_expected'])
        self.assertIsNone(summary['source_total'])
        self.assertEqual(1,summary['observed_reference_unique_ids'])
        self.assertEqual(24,len(summary['missing_reference_scopes']))
        self.assertFalse(summary['verified_complete'])

    def test_two_way_comparison_rejects_a_source_reference_omitting_known_v1_work(self):
        row,task=self.scope();a='2501.60016';b='2501.60017'
        self.index([a,b])
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page([a],1)):
            census.process(task)
        after=census._row(row['id'])
        self.assertEqual([a],after['source_ids']);self.assertEqual(1,after['source_total'])
        self.assertEqual([b],after['source_reference_missing_ids'])
        self.assertEqual([],after['missing_ids'])
        self.assertEqual('reference_refresh_needed',after['state'])
        self.assertIsNone(after['verified_at'])

    def test_post_reference_version_update_is_separate_from_a_proven_omission(self):
        row,task=self.scope();a='2501.60018';b='2501.60019'
        self.index([a,b])
        store.one("UPDATE paper_index_state SET latest_version_at='2026-11-04T00:00:00Z' WHERE candidate_id=(SELECT id FROM research_candidates WHERE candidate_key=%s) RETURNING candidate_id",('arxiv:'+b,))
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page([a],1)):
            census.process(task)
        after=census._row(row['id'])
        self.assertEqual([],after['source_reference_missing_ids']);self.assertEqual([b],after['post_reference_update_ids'])
        self.assertNotEqual('verified',after['state']);self.assertEqual(1,after['source_total'])

    def test_later_date_conflict_invalidates_live_summary_and_requeues_completed_scope(self):
        row,task=self.scope();identifier='2501.60020';self.index([identifier])
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page([identifier],1)):
            census.process(task)
        self.assertEqual('verified',census._row(row['id'])['state'])
        store.one("UPDATE paper_index_state SET submission_date_status='date_conflict_needs_review',normalized_at=clock_timestamp() WHERE candidate_id=(SELECT id FROM research_candidates WHERE candidate_key=%s) RETURNING candidate_id",('arxiv:'+identifier,))
        summary=census.coverage_summary(row['campaign_id'])
        self.assertEqual(0,summary['monthly_scopes_verified']);self.assertEqual(1,summary['date_unverified_count'])
        self.assertEqual(1,len(summary['stale_verified_scopes']))
        changed=census.invalidate_changed(row['campaign_id'])
        self.assertEqual(1,changed['invalidated_scopes']);self.assertEqual('queued',self.task(task)['state'])
        with patch.object(census.arxiv_monitor,'discover',side_effect=AssertionError('Committed source enumeration can be reconciled without refetch')):
            census.process(self.task(task))
        self.assertEqual('gaps_found',census._row(row['id'])['state'])

    def test_refreshed_reference_can_resolve_two_way_gap_without_losing_old_pages(self):
        row,task=self.scope();ids=['2501.60021','2501.60022'];self.index(ids)
        with patch.object(census.arxiv_monitor,'discover',side_effect=[self.page(ids[:1],1),self.page(ids,2)]):
            census.process(task)
            self.assertEqual('reference_refresh_needed',census._row(row['id'])['state'])
            # The native scheduler waits for next_run_at; this fixture invokes
            # the subsequent dispatch directly with the refreshed source set.
            census.process(self.task(task))
        after=census._row(row['id'])
        self.assertEqual('verified',after['state']);self.assertEqual(2,after['source_total'])
        self.assertEqual(2,after['generation']);self.assertEqual([],after['source_reference_missing_ids'])
        self.assertEqual(2,store.one('SELECT count(*) n FROM submission_census_pages WHERE scope_id=%s',(row['id'],))['n'])

    def test_daily_source_index_clock_changes_invalidate_even_unchanged_totals(self):
        row,task=self.scope()
        first=self.page(['2501.60023'],2,False);first['coverage']['feed_updated_at']='2026-11-03T00:00:00Z'
        second=self.page(['2501.60024'],2,True,start=1);second['coverage']['feed_updated_at']='2026-11-04T00:00:00Z'
        with patch.object(census.arxiv_monitor,'discover',side_effect=[first,second]):
            census.process(task);census.process(self.task(task))
        after=census._row(row['id'])
        self.assertEqual('source_index_snapshot_changed',after['error']['code'])
        self.assertFalse(after['source_complete']);self.assertIsNone(after['reference_index_updated_at'])

    def test_changing_nonmidnight_feed_metadata_does_not_restart_stable_page_chain(self):
        row,task=self.scope();ids=['2501.60101','2501.60102'];self.index(ids)
        first=self.page(ids[:1],2,False);first['coverage']['feed_updated_at']='2026-11-03T10:48:40Z'
        second=self.page(ids[1:],2,True,start=1);second['coverage'].update(feed_updated_at='2026-11-03T12:03:45Z',checked_at='2026-11-03T12:03:46Z')
        with patch.object(census.arxiv_monitor,'discover',side_effect=[first,second]):
            census.process(task)
            # Simulate the previous implementation's persisted response-time
            # field; it must be normalized through original source evidence.
            store.one("UPDATE submission_census_scopes SET reference_index_updated_at='2026-11-03T10:48:40Z' WHERE id=%s RETURNING id",(row['id'],))
            census.process(self.task(task))
        after=census._row(row['id'])
        self.assertEqual('verified',after['state']);self.assertEqual(1,after['generation'])
        self.assertEqual(ids,after['source_ids']);self.assertIsNone(after['reference_index_updated_at'])
        pages=store.rows('SELECT coverage FROM submission_census_pages WHERE scope_id=%s ORDER BY created_at',(row['id'],))
        self.assertEqual(['2026-11-03T10:48:40Z','2026-11-03T12:03:45Z'],[p['coverage']['source_feed_updated_at'] for p in pages])
        inspection=census._inspect_reference(after)
        self.assertEqual(datetime(2026,11,3,10,tzinfo=timezone.utc),inspection['reference_as_of'])
        self.assertEqual('first_HTTP_receipt_no_source_index_clock',inspection['reference_time_basis'])

    def test_original_local_midnight_survives_db_timezone_and_changed_day_invalidates(self):
        row,task=self.scope()
        first=self.page(['2501.60103'],2,False);first['coverage']['feed_updated_at']='2026-11-03T00:00:00-04:00'
        second=self.page(['2501.60104'],2,True,start=1);second['coverage']['feed_updated_at']='2026-11-04T00:00:00-04:00'
        with patch.object(census.arxiv_monitor,'discover',side_effect=[first,second]):
            census.process(task)
            self.assertEqual(datetime(2026,11,3,4,tzinfo=timezone.utc),census._reference_clock(census._row(row['id'])))
            census.process(self.task(task))
        self.assertEqual('source_index_snapshot_changed',census._row(row['id'])['error']['code'])

    def test_stored_db_midnight_cannot_prove_an_original_source_midnight(self):
        row,task=self.scope()
        store.one("UPDATE submission_census_scopes SET reference_index_updated_at='2026-11-03T00:00:00Z',first_checked_at='2026-11-03T01:00:00Z' WHERE id=%s RETURNING id",(row['id'],))
        inspection=census._inspect_reference(census._row(row['id']))
        self.assertEqual(datetime(2026,11,3,1,tzinfo=timezone.utc),inspection['reference_as_of'])
        self.assertEqual('first_HTTP_receipt_no_source_index_clock',inspection['reference_time_basis'])

    def test_weak_http_asof_uses_utc_day_for_coarse_oai_update_dates(self):
        row,task=self.scope();a,b='2501.60107','2501.60108';self.index([a,b])
        store.one("UPDATE paper_index_state SET latest_version_at='2026-11-01T00:00:00Z' WHERE candidate_id=(SELECT id FROM research_candidates WHERE candidate_key=%s) RETURNING candidate_id",('arxiv:'+b,))
        store.one("UPDATE research_candidates SET metadata=metadata||%s WHERE candidate_key=%s RETURNING id",(Jsonb({'oai_datestamp':'2026-11-04'}),'arxiv:'+b))
        page=self.page([a],1);page['coverage'].update(checked_at='2026-11-03T18:00:00Z',feed_updated_at='2026-11-03T18:01:00Z')
        with patch.object(census.arxiv_monitor,'discover',return_value=page):census.process(task)
        after=census._row(row['id'])
        self.assertEqual([b],after['post_reference_update_ids'])
        self.assertNotEqual('verified',after['state'])

    def test_nonmidnight_missing_clock_still_rejects_changed_totals(self):
        row,task=self.scope()
        first=self.page(['2501.60105'],2,False);first['coverage']['feed_updated_at']='2026-11-03T10:48:40Z'
        second=self.page(['2501.60106'],3,True,start=1);second['coverage']['feed_updated_at']='2026-11-03T12:03:45Z'
        with patch.object(census.arxiv_monitor,'discover',side_effect=[first,second]):
            census.process(task);census.process(self.task(task))
        self.assertEqual('source_total_changed',census._row(row['id'])['error']['code'])

    def test_clock_requires_aware_exact_midnight_literal_and_authenticates_raw_feed_metadata(self):
        for value in ('2026-11-03','2026-11-03T00:00:00','2026-11-03T00:00:00.0000001Z',
                      '2026-11-03T04:00:00Z','2026-11-03T12:26:40Z',datetime(2026,11,3,tzinfo=timezone.utc)):
            self.assertIsNone(census._index_clock({'feed_updated_at':value}))
        self.assertEqual(datetime(2026,11,3,4,tzinfo=timezone.utc),census._index_clock({'feed_updated_at':'2026-11-03T00:00:00-04:00'}))
        path=store.ROOT/'data/raw'/('SYNTHETIC-census-clock-'+uuid.uuid4().hex+'.xml')
        path.parent.mkdir(parents=True,exist_ok=True)
        raw=b'<feed xmlns="http://www.w3.org/2005/Atom"><updated>2026-11-03T12:26:40Z</updated><entry><updated>2026-11-03T00:00:00Z</updated></entry></feed>'
        with path.open('xb') as output:output.write(raw)
        coverage={'raw_path':str(path),'raw_sha256':hashlib.sha256(raw).hexdigest()}
        self.assertIsNone(census._index_clock(coverage))
        self.assertEqual('2026-11-03T12:26:40Z',coverage['source_feed_updated_at'])
        self.assertIsNone(census._index_clock({'raw_path':str(path),'raw_sha256':'f'*64}))

    def test_preserved_old_split_children_do_not_block_a_fresh_unsplit_reference(self):
        row,task=self.scope();identifier='2501.60025';self.index([identifier])
        with store.connection() as conn:
            child=census._create(conn,row['campaign_id'],'cs.AI',date(2025,1,1),date(2025,1,15),row['id'],row['root_id'])
            conn.execute("UPDATE submission_census_scopes SET state='needs_review' WHERE id=%s",(child,))
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page([identifier],1)):
            census.process(task)
        self.assertEqual('verified',census._row(row['id'])['state'])
        summary=census.coverage_summary(row['campaign_id'])
        self.assertEqual([],summary['unverified_child_scopes'])
        self.assertEqual(1,summary['monthly_scopes_verified'])

    def test_old_2359_reference_cannot_pass_and_new_generation_preserves_pages(self):
        row,task=self.scope();identifier='2501.60201';self.index([identifier])
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page([identifier],1)):
            census.process(task)
        store.one("UPDATE submission_census_pages SET coverage=coverage-'calendar_date_policy' WHERE scope_id=%s RETURNING id",(row['id'],))
        self.assertEqual(0,census.coverage_summary(row['campaign_id'])['monthly_scopes_verified'])
        with self.assertRaisesRegex(ValueError,'Legacy date-boundary'):
            census.reconcile(self.task(task))
        with patch.object(census.arxiv_monitor,'discover',side_effect=AssertionError('Reset before any changed-cursor source request')):
            census.process(self.task(task))
        after=census._row(row['id'])
        self.assertEqual(2,after['generation']);self.assertFalse(after['source_complete'])
        self.assertEqual({},after['cursor']);self.assertIsNone(after['verified_at'])
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page([identifier],1)):
            census.process(self.task(task))
        self.assertEqual('verified',census._row(row['id'])['state'])
        pages=store.rows('SELECT generation,coverage FROM submission_census_pages WHERE scope_id=%s ORDER BY generation',(row['id'],))
        self.assertEqual([1,2],[p['generation'] for p in pages])
        self.assertNotIn('calendar_date_policy',pages[0]['coverage'])
        self.assertEqual('utc-calendar-half-open-v2',pages[1]['coverage']['calendar_date_policy'])

    def test_unfinished_old_policy_cursor_is_reset_without_source_cursor_reuse(self):
        row,task=self.scope();page=self.page(['2501.60202'],2,False)
        with patch.object(census.arxiv_monitor,'discover',return_value=page):
            census.process(task)
        store.one("UPDATE submission_census_pages SET coverage=coverage-'calendar_date_policy' WHERE scope_id=%s RETURNING id",(row['id'],))
        with patch.object(census.arxiv_monitor,'discover',side_effect=AssertionError('Old cursor is never sent to a new query')):
            census.process(self.task(task))
        after=census._row(row['id'])
        self.assertEqual(2,after['generation']);self.assertEqual({},after['cursor'])
        self.assertEqual('calendar_date_query_policy_changed',after['error']['code'])
        self.assertEqual(1,store.one('SELECT count(*) n FROM submission_census_pages WHERE scope_id=%s',(row['id'],))['n'])

    def test_replayed_identical_metadata_is_rechecked_without_requeueing_clean_scope(self):
        row,task=self.scope();identifier='2501.60203';self.index([identifier])
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page([identifier],1)):
            census.process(task)
        store.one('''UPDATE paper_index_state SET normalized_at=clock_timestamp()
          WHERE candidate_id=(SELECT id FROM research_candidates WHERE candidate_key=%s) RETURNING candidate_id''',('arxiv:'+identifier,))
        check=census._inspect_reference(census._row(row['id']))
        self.assertTrue(check['normalization_changed_since_verification'])
        self.assertEqual(1,census.coverage_summary(row['campaign_id'])['monthly_scopes_verified'])
        self.assertEqual(0,census.invalidate_changed(row['campaign_id'])['invalidated_scopes'])
        self.assertEqual('completed',self.task(task)['state'])

    def test_old_policy_verified_scope_is_requeued_even_without_index_changes(self):
        row,task=self.scope();identifier='2501.60204';self.index([identifier])
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page([identifier],1)):
            census.process(task)
        store.one("UPDATE submission_census_pages SET coverage=coverage-'calendar_date_policy' WHERE scope_id=%s RETURNING id",(row['id'],))
        changed=census.invalidate_changed(row['campaign_id'])
        self.assertEqual(1,changed['invalidated_scopes'])
        self.assertEqual('date_query_policy_changed',changed['scopes'][0]['reason'])
        self.assertEqual('queued',self.task(task)['state'])

    def test_policy_invalidation_preserves_manual_task_pause(self):
        row,task=self.scope();identifier='2501.60205';self.index([identifier])
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page([identifier],1)):
            census.process(task)
        store.one("UPDATE submission_census_pages SET coverage=coverage-'calendar_date_policy' WHERE scope_id=%s RETURNING id",(row['id'],))
        store.one("UPDATE pipeline_queue SET state='paused' WHERE id=%s RETURNING id",(task['id'],))
        self.assertEqual(1,census.invalidate_changed(row['campaign_id'])['invalidated_scopes'])
        self.assertEqual('paused',self.task(task)['state'])

    def test_split_parent_cannot_aggregate_preserved_old_policy_children(self):
        row,task=self.scope()
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page(['2501.60206'],30001,False)):
            census.process(task)
        children=store.rows('SELECT * FROM submission_census_scopes WHERE parent_id=%s',(row['id'],))
        for child in children:
            store.one("UPDATE submission_census_scopes SET state='verified',source_complete=true,source_total=0,page_count=1,verified_at=now() WHERE id=%s RETURNING id",(child['id'],))
            store.one("UPDATE pipeline_queue SET state='completed' WHERE kind='independent_census' AND payload->>'census_id'=%s RETURNING id",(child['id'],))
        with patch.object(census.arxiv_monitor,'discover',side_effect=AssertionError('Old split children are requeued before aggregation')):
            census.process(self.task(task))
        after=census._row(row['id'])
        self.assertFalse(after['source_complete']);self.assertEqual('split_waiting',after['state'])
        states=store.rows("SELECT state FROM pipeline_queue WHERE kind='independent_census' AND payload->>'census_id'=ANY(%s)",([c['id'] for c in children],))
        self.assertEqual(['queued','queued'],sorted(t['state'] for t in states))

    def test_slow_invalidator_cannot_downgrade_a_newly_verified_generation(self):
        row,task=self.scope();identifier='2501.60207';self.index([identifier])
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page([identifier],1)):
            census.process(task)
        original=census._inspect_reference
        def refresh_during_inspection(old_row):
            check=original(old_row)
            # Model the historical worker replacing an old reference while
            # acceptance is still inspecting its previously captured row.
            store.one('''UPDATE submission_census_scopes SET generation=generation+1,
              state='verified',verified_at=clock_timestamp() WHERE id=%s RETURNING id''',(row['id'],))
            check['missing_ids']=['SYNTHETIC-stale-generation-gap']
            return check
        with patch.object(census,'_inspect_reference',side_effect=refresh_during_inspection):
            changed=census.invalidate_changed(row['campaign_id'])
        after=census._row(row['id'])
        self.assertEqual(0,changed['invalidated_scopes'])
        self.assertEqual(2,after['generation']);self.assertEqual('verified',after['state'])
        self.assertIsNotNone(after['verified_at']);self.assertEqual('completed',self.task(task)['state'])
