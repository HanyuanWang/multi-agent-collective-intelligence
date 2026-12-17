"""Isolated PG regressions for active-path version-history repair scheduling."""
import copy
from datetime import date
import uuid
from unittest.mock import patch

from tests.test_store import IsolatedPostgresTest
from psycopg.types.json import Jsonb
from rt_agent import history, monitor_store as ms, normalization, record_repair, store


class RecordRepairTests(IsolatedPostgresTest):
    def setUp(self):
        self.campaign_id='SYNTHETIC-'+uuid.uuid4().hex
        self.asset_id='SYNTHETIC-'+uuid.uuid4().hex
        seed=int(uuid.uuid4().hex[:8],16)
        self.ids=['2611.%05d'%((seed+i)%90000+10000) for i in range(4)]
        store.one('''INSERT INTO historical_campaigns(id,identity_key,target_start,target_end,harvest_cutoff,
          earliest_datestamp,config,discovery) VALUES(%s,%s,'2024-11-03','2026-11-02','2026-11-03','2007-01-01',%s,'{"synthetic":true}') RETURNING id''',
          (self.campaign_id,self.campaign_id,Jsonb({'preferred_metadata_prefix':'arXivRaw','bulk_bootstrap_asset':self.asset_id,
            'core':['cs.AI'],'cross':[],'science':[]})))
        store.one('''INSERT INTO bulk_snapshot_assets(id,source_manifest,archive_path,partial_path,member_name,state,verified_at)
          VALUES(%s,'{"synthetic":true}','SYNTHETIC.zip','SYNTHETIC.part','SYNTHETIC','verified',now()) RETURNING id''',(self.asset_id,))
        with store.connection() as conn:
            self.scan_id=history.enqueue(conn,'historical','bulk_snapshot_scan','SYNTHETIC-scan:'+self.asset_id,{'snapshot_id':self.asset_id})
            conn.execute("UPDATE pipeline_queue SET state='completed' WHERE id=%s",(self.scan_id,))
            conn.execute("INSERT INTO bulk_snapshot_scans(id,snapshot_id,state,total_records,matched_records) VALUES(%s,%s,'completed',2,2)",(self.scan_id,self.asset_id))
        self.tail_id=self.partition('completed',mapped=True)

    def partition(self,state='queued',mapped=False,prefix='arXivRaw',start='2026-10-24',end='2026-11-03'):
        pid=store.identifier()
        store.one('''INSERT INTO historical_partitions(id,campaign_id,identity_key,category,scope_type,set_spec,
          metadata_prefix,start_datestamp,end_datestamp,state,pagination_complete)
          VALUES(%s,%s,%s,'cs.AI','core','SYNTHETIC:cs',%s,%s,%s,%s,%s) RETURNING id''',
          (pid,self.campaign_id,pid,prefix,start,end,state,state=='completed'))
        if mapped:
            store.one('''INSERT INTO snapshot_oai_tails(campaign_id,snapshot_id,category,partition_id,overlap_days,source_snapshot_time)
              VALUES(%s,%s,'cs.AI',%s,7,now()) RETURNING partition_id''',(self.campaign_id,self.asset_id,pid))
        return pid

    def fallback_550(self):
        with store.connection() as conn:
            conn.execute('''INSERT INTO historical_partitions(id,campaign_id,identity_key,category,scope_type,set_spec,
              metadata_prefix,start_datestamp,end_datestamp,state)
              SELECT %s||n,%s,%s||n,'cs.AI','core','SYNTHETIC:old','arXivRaw','2024-11-03','2024-11-30','queued'
              FROM generate_series(1,550) n''',(self.campaign_id+'old',self.campaign_id,self.campaign_id+'old'))

    def task(self,ids=None,**extra):
        with store.connection() as conn:
            tid=history.enqueue(conn,'historical','arxiv_record_repair','SYNTHETIC-repair:'+uuid.uuid4().hex,
              dict(ids=ids or [self.ids[0]],campaign_id=self.campaign_id,force=False,generation=7,**extra))
        return store.one('SELECT * FROM pipeline_queue WHERE id=%s',(tid,))

    def live(self,task):return store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],))

    def found(self,aid=None):
        aid=aid or self.ids[0]
        coverage={'provider':'arxiv_official_oai_getrecord','metadata_prefix':'arXivRaw',
          'source_url':'https://oaipmh.arxiv.org/oai?SYNTHETIC','raw_sha256':'a'*64,'raw_path':'SYNTHETIC-official-record.xml'}
        return {'candidate':{'kind':'paper','url':'https://arxiv.org/abs/'+aid+'v1','title':'SYNTHETIC original submission',
          'metadata':{'arxiv_id':aid+'v1','canonical_arxiv_id':aid,'categories':['cs.AI'],'authors':[],
            'metadata_source':'arxiv_oai','oai_metadata_prefix':'arXivRaw','first_submitted_at':'2026-11-02',
            'first_submission_status':'verified_v1_history','source_url':coverage['source_url'],'raw_sha256':'a'*64,
            'version_history':[{'version':'v1','date':'2026-11-02T12:00:00Z'}]}},
          'coverage':coverage,'raw_sha256':'a'*64,'raw_path':coverage['raw_path']}

    def strong(self,aid):
        found=self.found(aid);saved=ms.save_page(self.new_job(),{'candidates':[found['candidate']]})[0]
        normalization.save_classification(saved['candidate_id'],saved['version_id'],found['candidate'])
        return saved

    def child(self,task):
        return store.one("SELECT * FROM pipeline_queue WHERE identity_key=%s",('record-repair:'+task['id']+':'+self.ids[0],))

    def test_550_queued_fallbacks_do_not_block_missing_date_repair_after_selected_bulk_done(self):
        self.fallback_550();task=self.task();found=self.found()
        with patch.object(record_repair.oai,'fetch_record',return_value=found) as fetch:
            record_repair.process(task)
        fetch.assert_called_once_with(self.ids[0],'arXivRaw')
        child=self.child(task)
        self.assertEqual(found['coverage'],child['payload']['coverage'])
        self.assertEqual(found['candidate'],child['payload']['candidates'][0])
        self.assertEqual('bulk_bootstrap',child['payload']['priority'])
        self.assertEqual(7,child['payload']['generation'])
        self.assertNotIn('force',child['payload'])
        self.assertEqual('waiting_children',self.live(task)['state'])
        self.assertIsNone(self.live(task)['completed_at'])

    def test_actual_bulk_metadata_pending_defers_before_any_per_id_api_request(self):
        task=self.task()
        with store.connection() as conn:
            history.enqueue(conn,'normalization','bulk_metadata_page','SYNTHETIC-pending:'+self.asset_id,{'snapshot_id':self.asset_id})
        with patch.object(record_repair.oai,'fetch_record',side_effect=AssertionError('No duplicate API work while bulk pending')):
            record_repair.process(task)
        self.assertEqual('retry_wait',self.live(task)['state'])
        self.assertEqual(1,self.live(task)['error']['pending_bulk_metadata'])

    def test_already_strong_ids_complete_before_unrelated_selected_bulk_work(self):
        self.strong(self.ids[0]);task=self.task()
        store.one("UPDATE bulk_snapshot_scans SET state='running' WHERE id=%s RETURNING id",(self.scan_id,))
        with patch.object(record_repair.oai,'fetch_record',side_effect=AssertionError('Existing strong v1 must skip API and deferral')):
            record_repair.process(task)
        self.assertEqual('completed',self.live(task)['state'])
        self.assertEqual(1,self.live(task)['cursor']['offset'])

    def test_selected_unfinished_tail_and_its_metadata_handoff_defer_but_old_metadata_does_not(self):
        task=self.task()
        store.one("UPDATE historical_partitions SET state='queued',pagination_complete=false WHERE id=%s RETURNING id",(self.tail_id,))
        with patch.object(record_repair.oai,'fetch_record',side_effect=AssertionError('Selected tail is active')):
            record_repair.process(task)
        self.assertEqual(1,self.live(task)['error']['remaining_raw_partitions'])
        store.one("UPDATE historical_partitions SET state='completed',pagination_complete=true WHERE id=%s RETURNING id",(self.tail_id,))
        with store.connection() as conn:
            child=history.enqueue(conn,'normalization','metadata_page','SYNTHETIC-tail:'+self.tail_id,{'partition_id':self.tail_id})
        with patch.object(record_repair.oai,'fetch_record',side_effect=AssertionError('Tail metadata remains pending')):
            record_repair.process(task)
        self.assertEqual(1,self.live(task)['error']['pending_tail_metadata'])
        store.one("UPDATE pipeline_queue SET state='completed' WHERE id=%s RETURNING id",(child,))
        fallback=self.partition()
        with store.connection() as conn:
            history.enqueue(conn,'normalization','metadata_page','SYNTHETIC-old:'+fallback,{'partition_id':fallback})
        with patch.object(record_repair.oai,'fetch_record',return_value=self.found()) as fetch:
            record_repair.process(task)
        self.assertEqual(1,fetch.call_count)

    def test_approved_finished_snapshot_duplicates_are_not_pending_bulk_work(self):
        task=self.task()
        store.one("UPDATE bulk_snapshot_scans SET state='completed_with_gaps',duplicate_records=93 WHERE id=%s RETURNING id",(self.scan_id,))
        with patch('rt_agent.snapshot_tail.scan_readiness',return_value={'ready':True}) as review,patch.object(record_repair.oai,'fetch_record',return_value=self.found()) as fetch:
            record_repair.process(task)
        self.assertEqual(1,review.call_count);self.assertEqual(1,fetch.call_count)
        self.assertEqual('completed_with_gaps',store.one('SELECT state FROM bulk_snapshot_scans WHERE id=%s',(self.scan_id,))['state'])

    def test_mixed_ids_skip_strong_and_atomic_handoff_waits_for_real_verified_normalization(self):
        self.strong(self.ids[1]);self.strong(self.ids[2]);task=self.task(ids=[self.ids[1],self.ids[0],self.ids[2]])
        original_payload=copy.deepcopy(task['payload'])
        with patch.object(record_repair.oai,'fetch_record',return_value=self.found()) as fetch:
            record_repair.process(task)
        fetch.assert_called_once_with(self.ids[0],'arXivRaw')
        self.assertEqual(3,self.live(task)['cursor']['offset'])
        self.assertEqual(original_payload,self.live(task)['payload'])
        with patch.object(record_repair.oai,'fetch_record',side_effect=AssertionError('Wait for committed normalization instead of refetching')):
            record_repair.process(task)
        self.assertEqual('waiting_children',self.live(task)['state'])
        self.strong(self.ids[0])
        with patch.object(record_repair.oai,'fetch_record',side_effect=AssertionError('Date proof already verified')):
            record_repair.process(task)
        self.assertEqual('completed',self.live(task)['state'])

    def test_weak_result_after_child_completion_needs_review_and_never_claims_complete(self):
        task=self.task()
        with patch.object(record_repair.oai,'fetch_record',return_value=self.found()):record_repair.process(task)
        child=self.child(task)
        store.one("UPDATE pipeline_queue SET state='completed' WHERE id=%s RETURNING id",(child['id'],))
        with patch.object(record_repair.oai,'fetch_record',side_effect=AssertionError('Do not refetch completed weak source endlessly')):record_repair.process(task)
        self.assertEqual('needs_review',self.live(task)['state'])
        self.assertIsNone(self.live(task)['completed_at'])

    def test_pause_before_or_during_acquisition_is_respected_and_existing_errors_are_retained(self):
        task=self.task()
        store.one("UPDATE pipeline_queue SET state='paused',error=%s WHERE id=%s RETURNING id",(Jsonb({'code':'SYNTHETIC-user-pause'}),task['id']))
        with patch.object(record_repair.oai,'fetch_record',side_effect=AssertionError('Manual pause is authoritative')):record_repair.process(task)
        self.assertEqual('paused',self.live(task)['state'])
        self.assertEqual({'code':'SYNTHETIC-user-pause'},self.live(task)['error'])
        store.one("UPDATE pipeline_queue SET state='queued' WHERE id=%s RETURNING id",(task['id'],))
        def pause(*args):
            store.one("UPDATE pipeline_queue SET state='paused' WHERE id=%s RETURNING id",(task['id'],))
            return self.found()
        with patch.object(record_repair.oai,'fetch_record',side_effect=pause):record_repair.process(task)
        self.assertEqual('paused',self.live(task)['state']);self.assertIsNone(self.child(task))

    def test_failed_atomic_handoff_rolls_back_cursor_and_wrong_source_id_is_not_enqueued(self):
        task=self.task()
        with patch.object(record_repair.oai,'fetch_record',return_value=self.found()),patch.object(history,'enqueue',side_effect=RuntimeError('SYNTHETIC enqueue interruption')):
            with self.assertRaisesRegex(RuntimeError,'interruption'):record_repair.process(task)
        self.assertEqual({},self.live(task)['cursor']);self.assertIsNone(self.child(task))
        with patch.object(record_repair.oai,'fetch_record',return_value=self.found(self.ids[3])):
            with self.assertRaisesRegex(ValueError,'requested source ID'):record_repair.process(task)
        self.assertEqual({},self.live(task)['cursor'])

    def test_pause_arriving_before_network_failure_is_not_overwritten_by_generic_retry(self):
        task=self.task()
        def pause_and_fail(*args):
            store.one("UPDATE pipeline_queue SET state='paused' WHERE id=%s RETURNING id",(task['id'],))
            raise RuntimeError('SYNTHETIC network interrupted after pause')
        with patch.object(record_repair.oai,'fetch_record',side_effect=pause_and_fail):
            result=record_repair.process(task)
        self.assertEqual('paused',result['state'])
        self.assertEqual('paused',self.live(task)['state'])
        self.assertEqual({},self.live(task)['cursor'])
