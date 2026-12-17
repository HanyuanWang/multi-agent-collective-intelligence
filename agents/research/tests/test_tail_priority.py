"""Real isolated PostgreSQL backup-before-priority regressions, no network."""
import copy,gzip,hashlib,json,sys,tempfile,uuid
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from rt_agent import history,store,tail_priority
from tests.test_store import IsolatedPostgresTest


class TailPriorityTests(IsolatedPostgresTest):
    def setUp(self):
        self.directory=Path(tempfile.mkdtemp(prefix='rt-SYNTHETIC-tail-priority-'))
        self.cid=store.identifier();self.sid='SYNTHETIC-'+store.identifier()
        store.one('''INSERT INTO historical_campaigns(id,identity_key,target_start,target_end,harvest_cutoff,
          earliest_datestamp,config,discovery) VALUES(%s,%s,'2024-11-03','2026-11-02','2026-11-03',
          '2007-01-01',%s,'{"synthetic":true}') RETURNING id''',(self.cid,self.cid,
          Jsonb({'core':['cs.AI'],'cross':[],'science':[],'bulk_bootstrap_asset':self.sid,'synthetic':True})))
        store.one('''INSERT INTO bulk_snapshot_assets(id,source_manifest,archive_path,partial_path,member_name)
          VALUES(%s,'{"synthetic":true}','SYNTHETIC/no-file.zip','SYNTHETIC/no-file.zip.part','SYNTHETIC.json') RETURNING id''',(self.sid,))
        self.pid=store.identifier();self.page=store.identifier()
        store.one('''INSERT INTO historical_partitions(id,campaign_id,identity_key,category,scope_type,set_spec,metadata_prefix,
          start_datestamp,end_datestamp,state,cursor,pages,pagination_complete)
          VALUES(%s,%s,%s,'cs.AI','core','SYNTHETIC:cs:AI','arXivRaw','2026-10-24','2026-11-03',
          'completed','{"SYNTHETIC_resumption_history":["old-token","exhausted"]}',1,true) RETURNING id''',
          (self.pid,self.cid,self.pid))
        store.one('''INSERT INTO snapshot_oai_tails(campaign_id,snapshot_id,category,partition_id,overlap_days,source_snapshot_time)
          VALUES(%s,%s,'cs.AI',%s,7,'2026-10-31T23:52:22Z') RETURNING partition_id''',(self.cid,self.sid,self.pid))
        store.one('''INSERT INTO harvest_pages(id,partition_id,page_key,request_cursor,next_cursor,exhausted,raw_sha256,
          raw_path,source_url,record_count,matching_count,unparsed,deleted,coverage)
          VALUES(%s,%s,%s,'{"token":"SYNTHETIC-before"}','{}',true,%s,'SYNTHETIC/retained.xml',
          'https://oaipmh.arxiv.org/oai?SYNTHETIC',1,1,'[]','[]','{"synthetic":true}') RETURNING id''',
          (self.page,self.pid,self.page,'0'*64))

    def task(self,state='queued',payload=None,role='normalization'):
        payload=payload or {'partition_id':self.pid,'source_url':'https://oaipmh.arxiv.org/oai?SYNTHETIC',
          'candidates':[{'title':'SYNTHETIC source metadata','metadata':{'version':'v3','quote':'SYNTHETIC evidence'}}],
          'force':False}
        with store.connection() as conn:qid=history.enqueue(conn,role,'metadata_page','SYNTHETIC:'+store.identifier(),payload)
        store.one('''UPDATE pipeline_queue SET state=%s,cursor='{"offset":17,"source_version":"v3"}',retry_count=4,
          error='{"code":"SYNTHETIC-retained-error"}',next_run_at=now()+interval '6 hours' WHERE id=%s RETURNING id''',(state,qid))
        return qid

    def row(self,qid):return store.one('SELECT * FROM pipeline_queue WHERE id=%s',(qid,))
    def run_priority(self):return tail_priority.prioritize(self.cid,self.directory)
    def source(self):
        return (store.one('SELECT * FROM historical_partitions WHERE id=%s',(self.pid,)),
          store.one('SELECT * FROM harvest_pages WHERE id=%s',(self.page,)))

    def test_backup_contains_exact_original_rows_and_only_priority_changes(self):
        queued=self.task();retry=self.task('retry_wait',{'page_id':self.page,'version':'SYNTHETIC-v2'})
        both=self.task('budget_wait',{'page_id':self.page,'partition_id':self.pid,'force':False,'priority':'normal'})
        ids=[queued,retry,both];before={qid:self.row(qid) for qid in ids};source=self.source()
        result=self.run_priority();self.assertEqual(3,result['changed_tasks'])
        path=Path(result['backup']['path']);raw=path.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),result['backup']['sha256'])
        with gzip.open(path,'rt',encoding='utf-8') as stream:backup=json.load(stream)
        originals={row['id']:row for row in backup['task_rows']}
        self.assertEqual(set(ids),set(originals));self.assertEqual(1,len(backup['source_partitions']))
        self.assertEqual(self.page,backup['source_harvest_pages'][0]['id'])
        for qid in ids:
            self.assertEqual(json.loads(json.dumps(before[qid],default=str)),originals[qid])
            expected=copy.deepcopy(before[qid]);expected['payload']['priority']='bulk_bootstrap'
            self.assertEqual(expected,self.row(qid))
        self.assertEqual(source,self.source())
        again=self.run_priority();self.assertEqual(0,again['changed_tasks']);self.assertIsNone(again['backup'])
        self.assertEqual(1,len(list(self.directory.glob('*.gz'))))
        self.assertEqual(raw,path.read_bytes())

    def test_running_completed_paused_and_unrelated_tasks_stay_identical(self):
        eligible=self.task();running=self.task('running');paused=self.task('paused');done=self.task('completed')
        unrelated=self.task(payload={'partition_id':'SYNTHETIC-unrelated','page_id':'SYNTHETIC-other'})
        wrong_role=self.task(role='historical')
        protected=[running,paused,done,unrelated,wrong_role];before={qid:self.row(qid) for qid in protected}
        result=self.run_priority();self.assertEqual(1,result['changed_tasks']);self.assertEqual(1,result['skipped']['running'])
        for qid in protected:self.assertEqual(before[qid],self.row(qid))
        self.assertFalse(self.row(eligible)['payload']['force'])

    def test_explicit_paused_or_cancel_requested_source_job_is_not_resumed(self):
        for status,action in (('paused',None),('queued','pause'),('queued','cancel'),('cancelled',None)):
            with self.subTest(status=status,action=action):
                job=store.create_job('backfill',{'synthetic':True},{'synthetic':True})['id']
                store.one('UPDATE research_jobs SET status=%s,requested_action=%s WHERE id=%s RETURNING id',(status,action,job))
                qid=self.task(payload={'page_id':self.page,'job_id':job});before=self.row(qid)
                result=self.run_priority();self.assertEqual(0,result['changed_tasks']);self.assertIsNone(result['backup'])
                self.assertEqual(before,self.row(qid))
                source_job=store.one('SELECT status,requested_action FROM research_jobs WHERE id=%s',(job,))
                self.assertEqual({'status':status,'requested_action':action},source_job)

    def test_paused_partition_job_protects_page_only_handoffs(self):
        store.one('''INSERT INTO research_jobs(id,mode,status,scope,budget) VALUES(%s,'backfill','paused',
          '{"synthetic":true}','{"synthetic":true}') RETURNING id''',(self.pid,))
        qid=self.task(payload={'page_id':self.page});before=self.row(qid)
        result=self.run_priority();self.assertEqual(0,result['changed_tasks'])
        self.assertEqual(before,self.row(qid));self.assertEqual(1,result['skipped']['paused_or_cancelled_job'])

    def test_backup_failure_rolls_back_before_any_task_change(self):
        qid=self.task();before=self.row(qid);source=self.source()
        with patch.object(tail_priority,'_backup',side_effect=OSError('SYNTHETIC backup-write failure')):
            with self.assertRaisesRegex(OSError,'backup-write'):self.run_priority()
        self.assertEqual(before,self.row(qid));self.assertEqual(source,self.source())

    def test_concurrently_locked_pending_task_is_skipped(self):
        locked=self.task();other=self.task('budget_wait');before=self.row(locked)
        with store.connection() as conn:
            conn.execute('SELECT id FROM pipeline_queue WHERE id=%s FOR UPDATE',(locked,))
            result=self.run_priority()
        self.assertEqual(1,result['changed_tasks']);self.assertEqual(1,result['skipped']['locked_or_changed'])
        self.assertEqual(before,self.row(locked));self.assertEqual('bulk_bootstrap',self.row(other)['payload']['priority'])
        with gzip.open(result['backup']['path'],'rt',encoding='utf-8') as stream:backup=json.load(stream)
        self.assertEqual([other],[row['id'] for row in backup['task_rows']])

    def test_incomplete_source_tail_cannot_trigger_a_priority_change(self):
        qid=self.task();before=self.row(qid)
        store.one("UPDATE historical_partitions SET state='queued',pagination_complete=false WHERE id=%s RETURNING id",(self.pid,))
        with self.assertRaisesRegex(ValueError,'pagination'):self.run_priority()
        self.assertEqual(before,self.row(qid));self.assertEqual([],list(self.directory.glob('*.gz')))


if __name__=='__main__':
    import unittest
    unittest.main()
