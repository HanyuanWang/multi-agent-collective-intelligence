"""Synthetic PostgreSQL regressions for snapshot bootstrap and independent audit.

No network requests occur. Each class owns a retained synthetic schema; prior
fixture records stay inspectable and are made not-due instead of removed.
"""
import copy,sys,types,uuid
from concurrent.futures import Future
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from rt_agent import history,pipeline,store,submission_census as census
from tests.test_store import IsolatedPostgresTest


class CensusBootstrapTests(IsolatedPostgresTest):
    def setUp(self):
        # Retained fixtures cannot compete with this test's explicit due tasks.
        store.one("UPDATE pipeline_queue SET next_run_at=now()+interval '100 years' RETURNING id")
        store.one("UPDATE historical_partitions SET next_run_at=now()+interval '100 years' RETURNING id")
        self.category='SYNTHETIC:'+uuid.uuid4().hex
        self.campaign_id=store.identifier()
        self.base=int(uuid.uuid4().hex[:8],16)%80000+10000
        self.offset=0
        store.one('''INSERT INTO historical_campaigns(id,identity_key,target_start,target_end,harvest_cutoff,
          earliest_datestamp,config,discovery) VALUES(%s,%s,'2025-01-01','2025-01-31','2025-02-01',
          '2007-01-01',%s,'{"synthetic":true}') RETURNING id''',
          (self.campaign_id,self.campaign_id,Jsonb({'synthetic':True,'core':[self.category],'cross':[],
            'science':[],'preferred_metadata_prefix':'arXivRaw'})))

    def identifier(self):
        self.offset+=1
        return '2501.%05d'%((self.base+self.offset)%90000+10000)

    def reference(self,ids,complete=True):
        with store.connection() as conn:
            sid=census._create(conn,self.campaign_id,self.category,date(2025,1,1),date(2025,1,31))
            conn.execute('''UPDATE submission_census_scopes SET state='gaps_found',source_complete=%s,
              source_total=%s,source_ids=%s,missing_ids=%s,page_count=1,first_checked_at=now(),last_checked_at=now()
              WHERE id=%s''',(complete,len(ids),Jsonb(ids),Jsonb(ids),sid))
            conn.execute('''INSERT INTO submission_census_pages(id,scope_id,generation,page_key,request_cursor,next_cursor,
              source_total,source_ids,raw_sha256,raw_path,source_url,coverage,unparsed,exhausted)
              VALUES(%s,%s,1,%s,'{}','{}',%s,%s,%s,'SYNTHETIC/no-network.xml',
              'https://export.arxiv.org/api/query?SYNTHETIC',%s,'[]',true)''',
              (store.identifier(),sid,store.identifier(),len(ids),Jsonb(ids),'0'*64,
               Jsonb({'synthetic':True,'calendar_date_policy':census.arxiv_monitor.DATE_SCOPE_POLICY,
                 'calendar_date_bounds':census.arxiv_monitor.calendar_date_bounds(
                     {'start_date':'2025-01-01','end_date':'2025-01-31'}),
                 'total_reported':len(ids),'unparsed_entries':[]})))
            rid=history.enqueue(conn,'historical','census_gap_repair','SYNTHETIC-repair:'+sid,
              {'census_id':sid,'generation':1,'ids':ids,'reference_recorded_before_repair':True})
        source_task=store.one("SELECT * FROM pipeline_queue WHERE kind='independent_census' AND payload->>'census_id'=%s",(sid,))
        return census._row(sid),store.one('SELECT * FROM pipeline_queue WHERE id=%s',(rid,)),source_task

    def source_receipt(self,sid):
        row=census._row(sid)
        return ({key:row[key] for key in ('generation','source_complete','source_total','source_ids','state','missing_ids','page_count','verified_at')},
          store.rows('SELECT id,generation,source_ids,raw_sha256,raw_path FROM submission_census_pages WHERE scope_id=%s ORDER BY generation,id',(sid,)))

    def indexed(self,aid,**changes):
        values={'first':'2025-01-10','status':'verified_v1_history','normalized':'normalized',
                'proof':{'source_url':'https://oaipmh.arxiv.org/oai?SYNTHETIC','basis':'SYNTHETIC v1 history'},
                'categories':[self.category]}
        values.update(changes);cid=store.identifier()
        store.one('''INSERT INTO research_candidates(id,candidate_key,kind,canonical_url,title,metadata)
          VALUES(%s,%s,'paper',%s,'SYNTHETIC bootstrap fixture',%s) RETURNING id''',
          (cid,'arxiv:'+aid,'https://arxiv.org/abs/'+aid,Jsonb({'synthetic':True,'categories':values['categories']})))
        store.one('''INSERT INTO paper_index_state(candidate_id,first_submitted_at,latest_version_at,target_membership,
          relevance,normalization_status,policy_version,index_date,submission_date_status,submission_date_evidence)
          VALUES(%s,%s,'2025-01-10T00:00:00Z','in_target','undetermined',%s,'SYNTHETIC',%s,%s,%s) RETURNING candidate_id''',
          (cid,values['first'],values['normalized'],values['first'],values['status'],Jsonb(values['proof'])))
        return cid

    def found(self,ids):
        return {'candidates':[{'url':'https://arxiv.org/abs/'+aid,'kind':'paper','title':'SYNTHETIC fetched fixture',
          'metadata':{'canonical_arxiv_id':aid,'categories':[self.category],'synthetic':True}} for aid in ids],
          'coverage':{'raw_sha256':'1'*64,'unparsed_entries':[],'synthetic':True}}

    def bulk(self,scan_state=None,l1_state=None):
        sid='SYNTHETIC-'+store.identifier()
        store.one('''INSERT INTO bulk_snapshot_assets(id,source_manifest,archive_path,partial_path,member_name)
          VALUES(%s,'{"synthetic":true}','SYNTHETIC/no-file.zip','SYNTHETIC/no-file.zip.part','SYNTHETIC.jsonl') RETURNING id''',(sid,))
        store.one("UPDATE historical_campaigns SET config=config||%s WHERE id=%s RETURNING id",(Jsonb({'bulk_bootstrap_asset':sid}),self.campaign_id))
        if scan_state:
            with store.connection() as conn:qid=history.enqueue(conn,'historical','bulk_snapshot_scan',sid,{'snapshot_id':sid})
            store.one('INSERT INTO bulk_snapshot_scans(id,snapshot_id,state) VALUES(%s,%s,%s) RETURNING id',(qid,sid,scan_state))
        if l1_state:
            with store.connection() as conn:qid=history.enqueue(conn,'normalization','bulk_metadata_page',sid+':L1',{'snapshot_id':sid})
            store.one('UPDATE pipeline_queue SET state=%s WHERE id=%s RETURNING id',(l1_state,qid))
        return sid

    def test_no_committed_reference_or_missing_preaudit_marker_never_fetches(self):
        row,task,_=self.reference([self.identifier()],False)
        for complete,marker in ((False,True),(True,False)):
            with self.subTest(complete=complete,marker=marker):
                store.one('UPDATE submission_census_scopes SET source_complete=%s WHERE id=%s RETURNING id',(complete,row['id']))
                task=copy.deepcopy(task);task['payload']['reference_recorded_before_repair']=marker
                before=self.source_receipt(row['id'])
                with patch.object(census.arxiv_monitor,'discover') as discover:
                    with self.assertRaises(ValueError):census.process_repair(task)
                discover.assert_not_called();self.assertEqual(before,self.source_receipt(row['id']))

    def test_superseded_generation_preserves_original_source_pages_and_never_fetches(self):
        aid=self.identifier();row,task,_=self.reference([aid])
        store.one('UPDATE submission_census_scopes SET generation=2 WHERE id=%s RETURNING id',(row['id'],))
        before=self.source_receipt(row['id'])
        with patch.object(census.arxiv_monitor,'discover') as discover:census.process_repair(task)
        discover.assert_not_called();self.assertEqual(before,self.source_receipt(row['id']))
        after=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],))
        self.assertEqual('completed_with_gaps',after['state'])
        self.assertEqual('reference_generation_superseded',after['error']['code'])
        self.assertEqual(1,before[1][0]['generation'])

    def test_pending_bulk_scan_or_l1_defers_without_api_or_rewriting_source_gap(self):
        row,task,_=self.reference([self.identifier()])
        for scan_state,l1_state in ((None,None),('queued',None),('completed','queued'),('completed','retry_wait'),('completed','needs_review')):
            with self.subTest(scan=scan_state,l1=l1_state):
                self.bulk(scan_state,l1_state)
                before=self.source_receipt(row['id'])
                with patch.object(census.arxiv_monitor,'discover') as discover:census.process_repair(task)
                discover.assert_not_called();self.assertEqual(before,self.source_receipt(row['id']))
                after=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],))
                self.assertEqual('queued',after['state']);self.assertEqual('bulk_bootstrap_in_progress',after['error']['code'])
                due=store.one('SELECT extract(epoch FROM next_run_at-now()) AS seconds FROM pipeline_queue WHERE id=%s',(task['id'],))
                self.assertGreater(float(due['seconds']),110)

    def test_repair_payload_must_be_bounded_and_contained_in_recorded_source_ids(self):
        ids=[self.identifier() for _ in range(101)];row,task,_=self.reference(ids)
        before=self.source_receipt(row['id'])
        for requested in ([ids[0],self.identifier()],ids):
            with self.subTest(request_size=len(requested)):
                forged=copy.deepcopy(task);forged['payload']['ids']=requested
                with patch.object(census.arxiv_monitor,'discover') as discover:
                    with self.assertRaises(ValueError):census.process_repair(forged)
                discover.assert_not_called();self.assertEqual(before,self.source_receipt(row['id']))

    def test_all_verified_existing_skip_network_but_require_fresh_independent_reconcile(self):
        ids=[self.identifier(),self.identifier()];row,task,source_task=self.reference(ids)
        for aid in ids:self.indexed(aid)
        self.bulk('completed','completed');before=self.source_receipt(row['id'])
        with patch.object(census.arxiv_monitor,'discover') as discover:census.process_repair(task)
        discover.assert_not_called();self.assertEqual(before,self.source_receipt(row['id']))
        after=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],))
        self.assertEqual('completed',after['state']);self.assertEqual(0,after['cursor']['network_requests'])
        self.assertEqual(sorted(ids),after['cursor']['satisfied_by_existing_verified_metadata'])
        self.assertTrue(after['cursor']['reference_state_not_changed'])
        self.assertIsNone(census._row(row['id'])['verified_at'])
        with patch.object(census.arxiv_monitor,'discover') as discover:result=census.reconcile(source_task)
        discover.assert_not_called();self.assertEqual('verified',result['state'])
        refreshed=self.source_receipt(row['id'])
        self.assertEqual(before[0]['source_ids'],refreshed[0]['source_ids']);self.assertEqual(before[0]['source_total'],refreshed[0]['source_total'])
        self.assertEqual(before[1],refreshed[1]);self.assertIsNotNone(census._row(row['id'])['verified_at'])

    def test_only_fully_qualified_existing_ids_skip_api_in_a_mixed_request(self):
        changes=[{}, {'status':'unknown_date'},{'first':None},{'first':'2024-12-31'},
          {'proof':{}},{'proof':{'source_url':''}},{'normalized':'pending'},
          {'categories':['SYNTHETIC:wrong-category']},{'categories':[]}]
        ids=[self.identifier() for _ in changes];row,task,_=self.reference(ids)
        for aid,change in zip(ids,changes):self.indexed(aid,**change)
        before=self.source_receipt(row['id']);expected=ids[1:]
        with patch.object(census.arxiv_monitor,'discover',return_value=self.found(expected)) as discover:census.process_repair(task)
        discover.assert_called_once_with({'provider':'arxiv_api','ids':expected},limit=100)
        self.assertEqual(before,self.source_receipt(row['id']))
        queued=store.one("SELECT payload FROM pipeline_queue WHERE role='normalization' AND payload->>'census_id'=%s",(row['id'],))
        self.assertEqual(expected,[item['metadata']['canonical_arxiv_id'] for item in queued['payload']['candidates']])
        self.assertTrue(queued['payload']['reference_gap_recorded_before_fetch'])

    def test_filtered_request_rejects_a_returned_id_already_satisfied_by_existing_data(self):
        ids=[self.identifier(),self.identifier()];row,task,_=self.reference(ids);self.indexed(ids[0])
        before=self.source_receipt(row['id'])
        with patch.object(census.arxiv_monitor,'discover',return_value=self.found(ids)) as discover:
            with self.assertRaisesRegex(ValueError,'unrequested'):census.process_repair(task)
        discover.assert_called_once_with({'provider':'arxiv_api','ids':[ids[1]]},limit=100)
        self.assertEqual(before,self.source_receipt(row['id']))
        self.assertIsNone(store.one("SELECT id FROM pipeline_queue WHERE role='normalization' AND payload->>'census_id'=%s",(row['id'],)))

    def partition(self,kind='historical',cursor=None):
        pid=store.identifier()
        store.one('''INSERT INTO historical_partitions(id,campaign_id,identity_key,category,scope_type,set_spec,
          metadata_prefix,start_datestamp,end_datestamp,partition_kind,cursor)
          VALUES(%s,%s,%s,%s,'core','SYNTHETIC:set','arXivRaw','2025-01-01','2025-02-01',%s,%s) RETURNING id''',
          (pid,self.campaign_id,pid,self.category,kind,Jsonb(cursor or {})))
        return pid

    def test_bulk_selection_defers_original_raw_partition_without_losing_checkpoints(self):
        old=self.partition(cursor={'resumption_token':'SYNTHETIC-preserved-token','page':17})
        sid=self.bulk('completed','completed');tail=self.partition()
        store.one('''INSERT INTO snapshot_oai_tails(campaign_id,snapshot_id,category,partition_id,overlap_days,source_snapshot_time)
          VALUES(%s,%s,%s,%s,7,'2025-01-25T00:00:00Z') RETURNING partition_id''',(self.campaign_id,sid,self.category,tail))
        before=store.one('SELECT * FROM historical_partitions WHERE id=%s',(old,))
        chosen=history.claim_partition('historical','SYNTHETIC-owner')
        self.assertEqual(tail,chosen['id']);self.assertIsNone(history.claim_partition('historical','SYNTHETIC-owner'))
        self.assertEqual(before,store.one('SELECT * FROM historical_partitions WHERE id=%s',(old,)))

    def test_incremental_remains_eligible_and_full_raw_can_resume_if_bulk_deselected(self):
        old=self.partition(cursor={'resumption_token':'SYNTHETIC-old'});self.bulk('completed','completed')
        inc=self.partition('incremental',{'resumption_token':'SYNTHETIC-live'})
        self.assertIsNone(history.claim_partition('historical','SYNTHETIC-owner'))
        self.assertEqual(inc,history.claim_partition('incremental','SYNTHETIC-owner')['id'])
        store.one("UPDATE historical_campaigns SET config=config-'bulk_bootstrap_asset' WHERE id=%s RETURNING id",(self.campaign_id,))
        self.assertEqual(old,history.claim_partition('historical','SYNTHETIC-owner')['id'])
        self.assertEqual({'resumption_token':'SYNTHETIC-old'},store.one('SELECT cursor FROM historical_partitions WHERE id=%s',(old,))['cursor'])

    def test_historical_loop_reserves_census_lane_alongside_oai_local_scan_and_priority_acl(self):
        with store.connection() as conn:
            local=history.enqueue(conn,'historical','bulk_snapshot_scan','SYNTHETIC-local:'+store.identifier(),{})
            reference=history.enqueue(conn,'historical','independent_census','SYNTHETIC-ref:'+store.identifier(),{})
            acl=history.enqueue(conn,'historical','acl_manifest_event','SYNTHETIC-acl:'+store.identifier(),{'priority':'user_requested'})
        class Stop:
            stopped=False
            def is_set(self):return self.stopped
            def wait(self,_):self.stopped=True;return True
        class Result:
            def fetchone(self):return {'acquired':True}
        class Lock:
            def execute(self,*_):return Result()
        @contextmanager
        def fake_connection():yield Lock()
        submitted=[]
        class Pool:
            def __init__(self,max_workers,**_):self.max_workers=max_workers
            def __enter__(self):return self
            def __exit__(self,*_):pass
            def submit(self,function,argument):submitted.append((function,argument));return Future()
        fake_store=types.SimpleNamespace(connection=fake_connection,one=lambda *args:None)
        with patch.object(pipeline,'store',fake_store),patch.object(pipeline,'ThreadPoolExecutor',Pool),\
             patch.object(pipeline.threading,'Thread'),patch.object(history,'recover'),\
             patch.object(history,'claim_partition',return_value={'id':'SYNTHETIC-oai'}):
            pipeline.loop('historical',Stop())
        self.assertEqual(4,len(submitted))
        self.assertEqual({'SYNTHETIC-oai',local,reference,acl},{argument['id'] for _,argument in submitted})
        self.assertEqual(['bulk_snapshot_scan','independent_census','acl_manifest_event'],[argument['kind'] for _,argument in submitted[1:]])


if __name__=='__main__':
    import unittest
    unittest.main()
