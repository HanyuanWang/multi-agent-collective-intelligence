"""Isolated PostgreSQL preserves old tasks and releases only proved exact content."""
from datetime import datetime,timedelta,timezone
import hashlib,sys,uuid
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from rt_agent import extraction,fulltext_equivalence as eq,history,monitor_store as ms,store
from test_store import IsolatedPostgresTest,synthetic_document


class FulltextEquivalenceTests(IsolatedPostgresTest):
    sequence=0
    def setup_work(self):
        self.arxiv='2601.'+str(int(uuid.uuid4().hex[:7],16)%90000+10000)
        self.key='arxiv:'+self.arxiv
        self.job=store.create_job('backfill',{'provider':'SYNTHETIC local'}, {'max_items':100,'max_seconds':30})
    def task(self,version='v1',state='queued',error=None):
        type(self).sequence+=1;n=self.sequence
        candidate={'url':'https://arxiv.org/abs/'+self.arxiv+version,'kind':'paper','title':'SYNTHETIC content equivalence',
          'metadata':{'arxiv_id':self.arxiv+version,'first_submitted_at':'2026-01-01','synthetic_observation':uuid.uuid4().hex}}
        saved=ms.save_page(self.job,{'candidates':[candidate]})[0]
        with store.connection() as conn:
            tid=history.enqueue(conn,'fulltext','acquire_candidate','SYNTHETIC-old:'+uuid.uuid4().hex,
              {'candidate_id':saved['candidate_id'],'metadata_version_id':saved['version_id'],'url':candidate['url']})
            conn.execute("UPDATE pipeline_queue SET state=%s,error=%s,created_at=%s,next_run_at='2026-11-05',cursor=%s WHERE id=%s",
              (state,Jsonb(error) if error else None,datetime(2026,10,1,tzinfo=timezone.utc)+timedelta(seconds=n),Jsonb({'original_checkpoint':n}),tid))
        return store.one('SELECT * FROM pipeline_queue WHERE id=%s',(tid,))
    def maintenance(self,batch=1000):
        with store.connection() as conn:
            tid=history.enqueue(conn,'historical',eq.KIND,'SYNTHETIC-coalesce:'+uuid.uuid4().hex,
              {'cutoff':'2026-11-04T00:00:00Z','batch_size':batch})
        for _ in range(100):
            task=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(tid,))
            result=eq.process(task)
            if result['grouping_complete']:return result
        self.fail('Bounded test queue did not reach EOF')
    def completed_content(self,parent,version='v1',corrupt=False):
        if not store.job(parent['id']):
            store.one("INSERT INTO research_jobs(id,mode,scope,budget) VALUES(%s,'backfill','{}','{}') RETURNING id",(parent['id'],))
        doc=synthetic_document(self.key,version,text='SYNTHETIC full paper method and experiments')
        raw=doc['sections'][0]['text'].encode();path=ROOT/'data/raw'/('SYNTHETIC-equivalence-'+uuid.uuid4().hex)
        with path.open('xb') as output:output.write(raw)
        doc.update(raw_path=str(path),raw_sha256=hashlib.sha256(raw).hexdigest(),content_status='fulltext_acquired',
          source_url='https://arxiv.org/html/'+self.arxiv+version,metadata={'arxiv_id':self.arxiv+version,'synthetic':True})
        result=store.ingest(doc,extraction.extract(doc),parent['id'])
        store.one("UPDATE pipeline_queue SET state='completed',cursor=%s WHERE id=%s RETURNING id",(Jsonb(result),parent['id']))
        if corrupt:path.write_bytes(b'SYNTHETIC intentionally corrupted test bytes')
        return result
    def row(self,task):return store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],))
    def test_checkpoint_before_raw_sweep_survives_process_interruption(self):
        self.setup_work();first=self.task();second=self.task()
        with store.connection() as conn:
            tid=history.enqueue(conn,'historical',eq.KIND,'SYNTHETIC-interrupt:'+uuid.uuid4().hex,
              {'cutoff':'2026-11-04T00:00:00Z','batch_size':1000})
        initial=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(tid,))
        with patch.object(eq,'sweep_completed',side_effect=RuntimeError('SYNTHETIC process interruption')):
            with self.assertRaises(RuntimeError):eq.process(initial)
        saved=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(tid,))
        self.assertEqual('queued',saved['state']);self.assertIsNone(saved['completed_at'])
        self.assertTrue(saved['cursor'].get('last_id'))
        eq.process(saved)
        self.assertEqual('waiting_content',self.row(second)['state'])
        artifact=self.completed_content(first);eq.release_completed(first,artifact['artifact_id'],artifact['version_id'])
        self.assertEqual('completed',self.row(second)['state'])

    def test_footer_cannot_overwrite_another_advanced_cursor(self):
        self.setup_work();self.task();self.task()
        with store.connection() as conn:
            tid=history.enqueue(conn,'historical',eq.KIND,'SYNTHETIC-concurrent:'+uuid.uuid4().hex,
              {'cutoff':'2026-11-04T00:00:00Z','batch_size':1000})
        def advanced(_):
            store.one('UPDATE pipeline_queue SET cursor=%s WHERE id=%s RETURNING id',
              (Jsonb({'SYNTHETIC_newer_checkpoint':True}),tid))
            return {'last_parent_id':'','released':0}
        with patch.object(eq,'sweep_completed',side_effect=advanced):
            eq.process(store.one('SELECT * FROM pipeline_queue WHERE id=%s',(tid,)))
        self.assertEqual({'SYNTHETIC_newer_checkpoint':True},store.one('SELECT cursor FROM pipeline_queue WHERE id=%s',(tid,))['cursor'])

    def test_same_version_metadata_is_waiting_not_falsely_completed_and_checkpoint_kept(self):
        self.setup_work();first=self.task();second=self.task();self.maintenance(batch=1)
        self.assertEqual('queued',self.row(first)['state']);self.assertEqual('waiting_content',self.row(second)['state'])
        ledger=store.one('SELECT * FROM fulltext_content_equivalences WHERE child_task_id=%s',(second['id'],))
        self.assertEqual(second['cursor'],ledger['original_task']['cursor'])
        self.assertEqual(second['payload'],self.row(second)['payload']);self.assertIsNone(ledger['released_at'])
        maintenance=store.one("SELECT state,cursor FROM pipeline_queue WHERE kind=%s ORDER BY created_at DESC LIMIT 1",(eq.KIND,))
        self.assertEqual('queued',maintenance['state'])
        self.assertEqual('waiting_for_verified_parent_content',maintenance['cursor']['phase'])
    def test_raw_sha_exact_version_is_required_before_releasing_children(self):
        self.setup_work();first=self.task();second=self.task();self.maintenance()
        artifact=self.completed_content(first)
        out=eq.release_completed(first,artifact['artifact_id'],artifact['version_id'])
        self.assertEqual(1,out['released']);child=self.row(second)
        self.assertEqual('completed',child['state']);self.assertEqual(0,child['cursor']['network_requests'])
        self.assertFalse(child['cursor']['deep_analysis_complete'])
        self.assertEqual(second['payload']['metadata_version_id'],child['cursor']['metadata_version_id'])
        self.assertEqual(0,eq.release_completed(first,artifact['artifact_id'],artifact['version_id'])['released'])
    def test_parent_manual_job_pause_blocks_reuse_even_with_verified_raw(self):
        self.setup_work();first=self.task();second=self.task();self.maintenance()
        artifact=self.completed_content(first)
        store.one("UPDATE research_jobs SET status='paused' WHERE id=%s RETURNING id",(first['id'],))
        result=eq.release_completed(first,artifact['artifact_id'],artifact['version_id'])
        self.assertEqual('parent_manually_stopped',result['reason'])
        self.assertEqual('waiting_content',self.row(second)['state'])
    def test_wrong_paper_version_or_tampered_raw_is_not_reused(self):
        self.setup_work();first=self.task();second=self.task();self.maintenance()
        wrong=self.completed_content(first,version='v2')
        self.assertEqual(0,eq.release_completed(first,wrong['artifact_id'],wrong['version_id'])['released'])
        good=self.completed_content(first,corrupt=True)
        self.assertEqual('raw_sha256_mismatch',eq.release_completed(first,good['artifact_id'],good['version_id'])['reason'])
        self.assertEqual('waiting_content',self.row(second)['state'])
    def test_manual_pause_running_child_unknown_version_and_v2_remain_separate(self):
        self.setup_work();first=self.task();second=self.task();paused=self.task(state='paused');running=self.task(state='running');v2=self.task(version='v2');unknown=self.task()
        store.one("UPDATE candidate_versions SET version_label='version_unknown' WHERE id=%s RETURNING id",(unknown['payload']['metadata_version_id'],))
        self.maintenance()
        self.assertEqual('paused',self.row(paused)['state']);self.assertEqual('running',self.row(running)['state'])
        self.assertEqual('queued',self.row(v2)['state']);self.assertEqual('queued',self.row(unknown)['state'])
        store.one("UPDATE pipeline_queue SET state='paused' WHERE id=%s RETURNING id",(second['id'],))
        artifact=self.completed_content(first);self.assertEqual(0,eq.release_completed(first,artifact['artifact_id'],artifact['version_id'])['released'])
        self.assertEqual('paused',self.row(second)['state'])
    def test_retry_after_is_not_advanced_and_budget_recovery_does_not_reset_usage(self):
        self.setup_work();first=self.task(state='retry_wait',error={'code':'rate_limited'});second=self.task()
        store.one("INSERT INTO budget_windows(role,window_start,daily_limit,used,next_reset_at) VALUES('fulltext',CURRENT_DATE,2000,100,now()+interval '1 day') ON CONFLICT(role) DO UPDATE SET daily_limit=2000,used=100,window_start=CURRENT_DATE RETURNING role")
        self.maintenance();self.assertEqual(first['next_run_at'],self.row(first)['next_run_at'])
        self.setup_work();budget=self.task(state='budget_wait',error={'code':'daily_budget_wait'});self.task();self.maintenance()
        self.assertEqual('queued',self.row(budget)['state'])
        self.assertEqual(100,store.one("SELECT used FROM budget_windows WHERE role='fulltext'")['used'])

    def test_z_more_than_thousand_children_continue_in_sweep_without_new_download(self):
        self.setup_work();first=self.task();second=self.task();self.maintenance()
        group=store.one('SELECT * FROM fulltext_content_parents WHERE parent_task_id=%s',(first['id'],))
        prefix='SYNTHETIC-overflow-'+uuid.uuid4().hex
        with store.connection() as conn:
            conn.execute("""INSERT INTO pipeline_queue(id,role,kind,identity_key,payload,state)
              SELECT md5(%s||n::text),'fulltext','acquire_candidate',%s||n::text,%s,'waiting_content'
              FROM generate_series(1,1000) n""",(prefix,prefix,Jsonb(second['payload'])))
            conn.execute("""INSERT INTO fulltext_content_equivalences(child_task_id,parent_task_id,content_key,source_metadata_version_id,original_task)
              SELECT q.id,%s,%s,%s,to_jsonb(q) FROM pipeline_queue q WHERE q.identity_key LIKE %s""",
              (first['id'],group['content_key'],second['payload']['metadata_version_id'],prefix+'%'))
        artifact=self.completed_content(first)
        self.assertEqual(1000,eq.release_completed(first,artifact['artifact_id'],artifact['version_id'])['released'])
        eq.sweep_completed()
        count=store.one('SELECT count(*) n FROM fulltext_content_equivalences WHERE parent_task_id=%s AND released_at IS NULL',(first['id'],))['n']
        self.assertEqual(0,count)
