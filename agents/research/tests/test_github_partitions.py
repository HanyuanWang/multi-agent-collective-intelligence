"""Durable partition integration tests; fixtures never claim real GitHub changes."""
import copy
from datetime import datetime,timezone
from pathlib import Path
import sys
import uuid
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from rt_agent import github_partitions as gp,history,store
from rt_agent.acquisition import AcquisitionError
from test_store import IsolatedPostgresTest


def page(*,number=1,exhausted=False,total=2,incomplete=False,needs_partition=False,records=1):
    candidates=[]
    for _ in range(records):
        serial=uuid.uuid4().int%100000000000000
        name='synthetic-'+str(serial)
        candidates.append({'kind':'repository','title':'SYNTHETIC TEST '+name,
          'url':'https://github.com/SyntheticFixture/'+name,
          'metadata':{'repository_id':serial,'full_name':'SyntheticFixture/'+name,
                      'synthetic':True,'pushed_at':'2026-11-01T00:00:00Z'}})
    return {'candidates':candidates,'cursor':{'page':number,'seen':number*records},
      'exhausted':exhausted,'coverage':{'provider':'github_search','total_reported':total,
        'incomplete_results':incomplete,'needs_partition':needs_partition,
        'raw_responses':[{'url':'https://api.github.com/search/repositories','raw_path':'SYNTHETIC_TEST'}]}}


class GitHubPartitionTests(IsolatedPostgresTest):
    def parent(self,start='2026-11-01',end='2026-11-04',**extra):
        scope={'provider':'github_search','query':'SYNTHETIC TEST','start_date':start,'end_date':end,**extra}
        return store.create_job('backfill',scope,{'max_items':100,'max_seconds':30})

    def split(self,job=None):
        job=job or self.parent()
        cp={}
        ids=gp.split_search(job,cp,page(total=2401,needs_partition=True))
        return job,cp,ids

    def task(self,task_id):
        return store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task_id,))

    def done(self,task_id):
        store.one("UPDATE pipeline_queue SET state='completed' WHERE id=%s RETURNING id",(task_id,))

    def test_split_nonoverlapping_dates_and_idempotent_checkpoint(self):
        job,cp,ids=self.split()
        self.assertEqual(2,len(ids))
        rows=[self.task(item) for item in ids]
        self.assertEqual([('2026-11-01','2026-11-02'),('2026-11-03','2026-11-04')],
                         [(row['payload']['start_date'],row['payload']['end_date']) for row in rows])
        self.assertEqual(job['scope'],rows[0]['payload']['original_scope'])
        self.assertEqual(ids,gp.split_search(job,cp,page(total=9999,needs_partition=True)))
        fresh={}
        self.assertEqual(ids,gp.split_search(job,fresh,page(total=9999,needs_partition=True)))
        self.assertEqual('pending',gp.parent_status(ids))

    def test_every_page_is_saved_and_resume_uses_durable_cursor(self):
        _,_,ids=self.split()
        task=self.task(ids[0])
        first=page(number=1,records=3,total=4)
        second=page(number=2,records=1,total=4,exhausted=True)
        with patch.object(gp.github_monitor,'discover_search',side_effect=[first,second]) as fetch:
            gp.process(task)
            resumed=self.task(task['id'])
            self.assertEqual('queued',resumed['state'])
            self.assertEqual(3,resumed['cursor']['metadata_seen'])
            reference=store.job(task['id'])
            self.assertEqual('pipeline_reference',reference['processing_role'])
            self.assertEqual('pipeline_managed',reference['status'])
            gp.process(resumed)
            self.assertEqual(first['cursor'],fetch.call_args.args[1])
        final=self.task(task['id'])
        self.assertEqual('completed',final['state'])
        self.assertEqual(4,final['cursor']['metadata_seen'])
        self.assertEqual(2,final['cursor']['pages'])
        self.assertEqual(4,store.one('SELECT count(*) AS n FROM candidate_observations WHERE job_id=%s',(task['id'],))['n'])
        self.assertEqual('completed',store.job(task['id'])['status'])

    def test_saturated_single_day_keeps_all_metadata_and_explicit_gap(self):
        _,_,ids=self.split(self.parent(end='2026-11-02'))
        task=self.task(ids[0])
        with patch.object(gp.github_monitor,'discover_search',return_value=page(records=3,total=1800,incomplete=True)):
            gp.process(task)
        row=self.task(task['id'])
        self.assertEqual('needs_review',row['state'])
        self.assertEqual('single_day_search_window_unverifiable',row['error']['code'])
        self.assertEqual(3,store.one('SELECT count(*) AS n FROM candidate_observations WHERE job_id=%s',(task['id'],))['n'])
        self.assertEqual('needs_review',gp.parent_status(ids))

    def test_recursive_children_complete_before_parent_and_waiting_does_no_api(self):
        _,_,ids=self.split()
        task=self.task(ids[0])
        with patch.object(gp.github_monitor,'discover_search',return_value=page(total=1001,exhausted=False)) as fetch:
            gp.process(task)
            waiting=self.task(task['id'])
            self.assertEqual('waiting_children',waiting['state'])
            grandchildren=waiting['cursor']['children']
            gp.process(waiting)
            self.assertEqual(1,fetch.call_count)
        self.done(grandchildren[0])
        self.assertEqual('pending',gp.parent_status(ids))
        self.done(grandchildren[1])
        self.assertEqual('pending',gp.parent_status(ids))
        self.assertEqual('completed',self.task(task['id'])['state'])
        self.done(ids[1])
        self.assertEqual('completed',gp.parent_status(ids))

    def test_retry_after_preserves_saved_cursor_and_defers_next_attempt(self):
        _,_,ids=self.split()
        task=self.task(ids[0])
        cursor={'search_cursor':{'page':7,'seen':700},'pages':7,'metadata_seen':700}
        store.one('UPDATE pipeline_queue SET cursor=%s WHERE id=%s RETURNING id',(Jsonb(cursor),task['id']))
        task=self.task(task['id'])
        before=datetime.now(timezone.utc)
        with patch.object(gp.github_monitor,'discover_search',side_effect=AcquisitionError('SYNTHETIC 429',code='rate_limit',retry_after=900)):
            gp.process(task)
        row=self.task(task['id'])
        self.assertEqual('retry_wait',row['state'])
        self.assertEqual(cursor,row['cursor'])
        self.assertEqual(1,row['retry_count'])
        self.assertGreaterEqual((row['next_run_at']-before).total_seconds(),899)

    def test_unbounded_default_window_never_proves_original_complete(self):
        job=store.create_job('backfill',{'provider':'github_search','query':'SYNTHETIC TEST'},{'max_items':100})
        _,cp,ids=self.split(job)
        self.assertFalse(cp['github_partition_scope']['scope_confirmed'])
        for task_id in ids:
            with patch.object(gp.github_monitor,'discover_search',return_value=page(exhausted=True,total=0,records=0)):
                gp.process(self.task(task_id))
        self.assertEqual('needs_review',gp.parent_status(ids))

    def test_monitor_lower_date_remains_frozen_during_delayed_retry(self):
        bounds=gp._bounds({'query':'SYNTHETIC created:>=2026-10-01','discovery_days':3},{})
        self.assertEqual('2026-10-01',bounds['start_date'])

    def test_saturated_initial_single_day_creates_terminal_review_without_api(self):
        _,_,ids=self.split(self.parent(end='2026-11-01'))
        with patch.object(gp.github_monitor,'discover_search') as fetch:
            gp.process(self.task(ids[0]))
            fetch.assert_not_called()
        self.assertEqual('needs_review',gp.parent_status(ids))

    def test_recursive_gap_propagates_and_missing_child_is_not_success(self):
        _,_,ids=self.split()
        task=self.task(ids[0])
        with patch.object(gp.github_monitor,'discover_search',return_value=page(total=2000)):
            gp.process(task)
        children=self.task(task['id'])['cursor']['children']
        store.one("UPDATE pipeline_queue SET state='needs_review' WHERE id=%s RETURNING id",(children[0],))
        self.assertEqual('needs_review',gp.parent_status(ids))
        self.assertEqual('needs_review',self.task(task['id'])['state'])
        self.assertEqual('needs_review',gp.parent_status(['synthetic-nonexistent-task']))
