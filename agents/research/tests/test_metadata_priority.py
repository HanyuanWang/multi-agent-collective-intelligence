"""A bounded local scheduling lease never mutates tasks or source limits."""
import json,sys,tempfile,unittest
from pathlib import Path
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from rt_agent import metadata_priority as policy,history,store
from test_store import IsolatedPostgresTest


def lease(ids,now):
    return {'kind':'metadata_reference_priority','version':1,'created_at':now.isoformat(),
        'until':(now+timedelta(minutes=10)).isoformat(),'task_ids':ids}


class LeaseValidationTests(unittest.TestCase):
    def test_expiration_future_start_timezone_and_too_long_cannot_pause_work(self):
        now=datetime.now(timezone.utc);base=lease(['a'*32],now)
        self.assertIsNone(policy.parse_lease(base,now+timedelta(minutes=10)))
        self.assertIsNone(policy.parse_lease(base,now-timedelta(seconds=1)))
        self.assertIsNone(policy.parse_lease(dict(base,created_at=now.replace(tzinfo=None).isoformat()),now))
        self.assertIsNone(policy.parse_lease(dict(base,until=(now+timedelta(seconds=601)).isoformat()),now))
    def test_invalid_scope_never_queries_database(self):
        now=datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as folder,patch.object(store,'one') as query:
            p=Path(folder)/'lease.json'
            for value in (lease([],now),lease(['wrong-id'],now),lease(['a'*32]*2,now),lease([{}],now),{'kind':'different'},[]):
                p.write_text(json.dumps(value),encoding='utf8');self.assertEqual(0,policy.pause_seconds(p,now))
            p.write_text('{incomplete',encoding='utf8');self.assertEqual(0,policy.pause_seconds(p,now))
            self.assertEqual(0,policy.pause_seconds(Path(folder)/'absent',now));query.assert_not_called()


class LeaseDatabaseTests(IsolatedPostgresTest):
    def new_task(self,kind='independent_census'):
        with store.connection() as c:identifier=history.enqueue(c,'historical',kind,store.identifier(),{'synthetic':True})
        return store.one('SELECT * FROM pipeline_queue WHERE id=%s',(identifier,))
    def test_live_task_yields_then_manual_pause_or_completion_resumes_without_changes(self):
        now=datetime.now(timezone.utc);task=self.new_task()
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'lease.json';p.write_text(json.dumps(lease([task['id']],now)),encoding='utf8')
            self.assertEqual(2,policy.pause_seconds(p,now))
            self.assertEqual(task,store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],)))
            for state in ('paused','cancelled','completed','completed_with_gaps'):
                store.one('UPDATE pipeline_queue SET state=%s WHERE id=%s RETURNING id',(state,task['id']))
                self.assertEqual(0,policy.pause_seconds(p,now))
    def test_other_kind_disabled_and_distant_retry_do_not_hold_lease(self):
        now=datetime.now(timezone.utc);task=self.new_task('metadata_page')
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'lease.json';p.write_text(json.dumps(lease([task['id']],now)),encoding='utf8')
            self.assertEqual(0,policy.pause_seconds(p,now))
            task=self.new_task();p.write_text(json.dumps(lease([task['id']],now)),encoding='utf8')
            store.one('UPDATE pipeline_queue SET state=%s WHERE id=%s RETURNING id',('disabled',task['id']))
            self.assertEqual(0,policy.pause_seconds(p,now))
            store.one("UPDATE pipeline_queue SET state='retry_wait',next_run_at=now()+interval '1 hour' WHERE id=%s RETURNING id",(task['id'],))
            self.assertEqual(0,policy.pause_seconds(p,now))
            self.assertEqual(0,policy.pause_seconds(p,now+timedelta(minutes=11)))
