"""Long-task lane isolation; synthetic scheduling, never source-coverage proof."""
import os,sys,types,unittest,uuid
from concurrent.futures import Future
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from rt_agent import history,pipeline,store
from tests.test_store import IsolatedPostgresTest


class Stop:
    def __init__(self,ticks=3,on_wait=None):
        self.ticks=ticks;self.waits=0;self.on_wait=on_wait
    def is_set(self):return self.waits>=self.ticks
    def wait(self,seconds):
        self.waits+=1
        if self.on_wait:self.on_wait(self.waits)
        return self.is_set()


class Harness:
    def __init__(self,leader=True):
        self.leader=leader;self.lock_queries=[];self.pools=[];self.submitted=[];self.exited=False
        harness=self
        class Result:
            def fetchone(self):return {'acquired':harness.leader}
        class Lock:
            autocommit=False
            def execute(self,sql,args=()):harness.lock_queries.append((sql,args));return Result()
        @contextmanager
        def connection():yield Lock()
        self.store=types.SimpleNamespace(connection=connection,one=lambda *args:None)
        class Pool:
            def __init__(self,max_workers,**kwargs):harness.pools.append((max_workers,kwargs))
            def __enter__(self):return self
            def __exit__(self,*args):harness.exited=True
            def submit(self,function,task):
                future=Future();harness.submitted.append((function,task,future));return future
        self.pool=Pool

    def run(self,stop,claim=None):
        with patch.object(pipeline,'store',self.store),patch.object(pipeline,'ThreadPoolExecutor',self.pool),\
             patch.object(pipeline.threading,'Thread') as thread,patch.object(history,'recover') as recover:
            if claim is None:
                pipeline.loop('linking',stop)
            else:
                with patch.object(history,'claim_pipeline',side_effect=claim):pipeline.loop('linking',stop)
            return thread,recover


class LinkingLaneDispatchTests(unittest.TestCase):
    def task(self,lane,serial=1):
        return {'id':'SYNTHETIC-'+lane+'-'+str(serial),'role':'linking',
                'kind':{'acceptance':'coverage_acceptance','audit':'coverage_audit','analysis':'technical_analysis','general':'paper_identity_sweep'}[lane]}

    def claim(self,calls):
        def choose(role,owner,*,kinds=None,exclude_kinds=None):
            self.assertEqual('linking',role);self.assertEqual('linking:'+str(os.getpid()),owner)
            if kinds==['coverage_acceptance']:
                self.assertIsNone(exclude_kinds);lane='acceptance'
            elif kinds==['coverage_audit']:
                self.assertIsNone(exclude_kinds);lane='audit'
            elif kinds==['technical_analysis']:
                self.assertIsNone(exclude_kinds);lane='analysis'
            else:
                self.assertIsNone(kinds)
                self.assertEqual(['coverage_acceptance','coverage_audit','technical_analysis'],exclude_kinds);lane='general'
            calls.append(lane)
            return self.task(lane,calls.count(lane))
        return choose

    def test_unfinished_acceptance_and_identity_futures_do_not_starve_audits_or_repeat_claims(self):
        harness=Harness();calls=[];thread,recover=harness.run(Stop(4),self.claim(calls))
        self.assertEqual(['acceptance','audit','analysis','general'],calls)
        self.assertEqual([4],[workers for workers,_ in harness.pools])
        self.assertTrue(harness.exited)
        self.assertTrue(all(function is pipeline.process for function,_,_ in harness.submitted))
        self.assertTrue(all(not future.done() and not future.cancelled() for _,_,future in harness.submitted))
        self.assertEqual(1,len([query for query,_ in harness.lock_queries if 'pg_try_advisory_lock' in query]))
        self.assertEqual(4,len([query for query,_ in harness.lock_queries if query=='SELECT 1']))
        recover.assert_called_once_with('linking');thread.assert_called_once()
        self.assertIs(pipeline.pulse,thread.call_args.kwargs['target'])
        self.assertEqual('linking',thread.call_args.kwargs['args'][0])
        thread.return_value.start.assert_called_once()

    def test_finished_audit_lane_reclaims_while_other_long_tasks_remain_pending(self):
        harness=Harness();calls=[]
        def on_wait(tick):
            if tick==1:
                audit=next(future for _,task,future in harness.submitted if task['kind']=='coverage_audit')
                audit.set_result(None)
        harness.run(Stop(3,on_wait),self.claim(calls))
        self.assertEqual(['acceptance','audit','analysis','general','audit'],calls)
        self.assertEqual(1,sum(task['kind']=='coverage_acceptance' for _,task,_ in harness.submitted))
        self.assertEqual(2,sum(task['kind']=='coverage_audit' for _,task,_ in harness.submitted))
        self.assertEqual(1,sum(task['kind']=='paper_identity_sweep' for _,task,_ in harness.submitted))

    def test_empty_specialized_lanes_do_not_prevent_general_work(self):
        harness=Harness();calls=[]
        def choose(role,owner,**filters):
            calls.append(filters)
            return self.task('general') if filters.get('exclude_kinds') else None
        harness.run(Stop(2),choose)
        self.assertEqual(1,len(harness.submitted))
        self.assertEqual('paper_identity_sweep',harness.submitted[0][1]['kind'])
        self.assertEqual(2,sum(filters.get('kinds')==['coverage_audit'] for filters in calls))
        self.assertEqual(2,sum(filters.get('kinds')==['coverage_acceptance'] for filters in calls))

    def test_second_role_leader_cannot_start_threads_recover_or_claim(self):
        harness=Harness(leader=False)
        with patch.object(history,'claim_pipeline') as claim:
            thread,recover=harness.run(Stop(1))
        self.assertEqual(1,len(harness.lock_queries));self.assertEqual([],harness.pools)
        claim.assert_not_called();thread.assert_not_called();recover.assert_not_called()

    def test_existing_stop_dispatches_nothing_and_leaves_pending_state_untouched(self):
        harness=Harness()
        with patch.object(history,'claim_pipeline') as claim:
            harness.run(Stop(0))
        claim.assert_not_called();self.assertEqual([],harness.submitted);self.assertTrue(harness.exited)


class LinkingLanePostgresTests(IsolatedPostgresTest):
    def test_real_skip_locked_claims_preserve_kinds_priority_and_one_task_per_lane(self):
        queued={}
        with store.connection() as conn:
            for kind in ('coverage_acceptance','coverage_audit','paper_identity_sweep'):
                queued[kind]=[]
                for i in range(2):
                    tid=history.enqueue(conn,'linking',kind,'SYNTHETIC-lane-'+uuid.uuid4().hex,
                        {'synthetic':True,'force':kind!='coverage_audit','fixture_serial':i})
                    queued[kind].append(tid)
        harness=Harness();harness.run(Stop(3))
        picked={task['kind']:task['id'] for _,task,_ in harness.submitted}
        self.assertEqual(set(queued),set(picked));self.assertEqual(3,len(harness.submitted))
        for kind,ids in queued.items():
            states=store.rows('SELECT id,state,claimed_by FROM pipeline_queue WHERE id=ANY(%s)',(ids,))
            running=[row for row in states if row['state']=='running']
            waiting=[row for row in states if row['state']=='queued']
            self.assertEqual(1,len(running));self.assertEqual(1,len(waiting))
            self.assertEqual(picked[kind],running[0]['id'])
            self.assertEqual('linking:'+str(os.getpid()),running[0]['claimed_by'])
        # Force-priority ordinary tasks never consume either dedicated lane.
        self.assertTrue(all(task['kind'] in queued for _,task,_ in harness.submitted))


if __name__=='__main__':unittest.main()
