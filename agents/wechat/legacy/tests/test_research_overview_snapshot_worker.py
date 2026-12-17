"""Actual durable worker dispatch and scheduling, disposable PG, blocked HTTP."""
import sys,unittest,uuid,hashlib
from pathlib import Path
from unittest.mock import patch
from contextlib import ExitStack
r=Path(__file__).resolve().parents[1];sys.path[:0]=[str(r.parent/'.local-deps'),str(r)]
import wi_db as db
import wi_worker as worker
import wi_research_quality as q
import wi_research_overview_snapshot as snap
class OverviewSnapshotWorkerPGTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.previous=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=cls.schema;db.migrate()
  cls.block=ExitStack();cls.block.enter_context(patch('requests.sessions.Session.request',side_effect=AssertionError('NoHTTP snapshot worker test')))
 @classmethod
 def tearDownClass(cls):
  from psycopg import sql
  try:
   with db.connection() as c:c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
  finally:db.SCHEMA=cls.previous;cls.block.close()
 def setUp(self):
  with db.connection() as c:c.execute('TRUNCATE rq_overview_snapshots,jobs CASCADE')
  self.fp=q.overview_snapshot_fingerprint()
 def test_real_claim_priority_dispatch_actual_SQL_complete_DB_and_other_jobs_preserved(self):
  others=[db.enqueue('article_search',{'synthetic_fixture_only':True},'isolated-other-'+uuid.uuid4().hex) for _ in range(3)]
  before=db.rows('SELECT * FROM jobs WHERE id=ANY(%s) ORDER BY id',([x['id'] for x in others],))
  queued=snap.ensure_refresh_job(sql_fingerprint=self.fp);job=worker.claim()
  self.assertEqual(job['id'],queued['job']['id']);self.assertEqual(job['kind'],snap.KIND);self.assertEqual(job['max_attempts'],2)
  worker.run_job(job)
  finished=db.one('SELECT * FROM jobs WHERE id=%s',(job['id'],));self.assertEqual(finished['status'],'completed',finished['error'])
  stored=db.one('SELECT * FROM rq_overview_snapshots WHERE job_id=%s',(job['id'],));self.assertIsNotNone(stored)
  result=q.overview_snapshot();self.assertEqual(result['statistics_snapshot']['snapshot_id'],stored['id']);self.assertEqual(result['statistics_snapshot']['refresh_state'],'READY');self.assertFalse(result['statistics_snapshot']['stale'])
  self.assertEqual(before,db.rows('SELECT * FROM jobs WHERE id=ANY(%s) ORDER BY id',([x['id'] for x in others],)))
  self.assertEqual(finished['network_attempts'],0);self.assertEqual(stored['sql_fingerprint'],self.fp)
  self.assertEqual(snap._sha(stored['payload']['sql']['overview_grouped_plan']),self.fp);self.assertEqual(stored['payload']['statistics_computation']['execution_mode'],'GROUPED_REPEATABLE_READ')
 def test_real_worker_failure_has_one_retry_terminal_two_attempts_and_period_dedupe(self):
  queued=snap.ensure_refresh_job(sql_fingerprint=self.fp)
  for attempt in [1,2]:
   if attempt==2:db.one('UPDATE jobs SET available_at=now() WHERE id=%s RETURNING id',(queued['job']['id'],))
   job=worker.claim();self.assertEqual(job['attempts'],attempt)
   with patch.object(q,'overview_background',side_effect=RuntimeError('isolated deliberate SQL failure')):worker.run_job(job)
   current=db.one('SELECT * FROM jobs WHERE id=%s',(job['id'],))
   self.assertEqual(current['status'],'retry_wait' if attempt==1 else 'failed');self.assertEqual(current['network_attempts'],0)
  self.assertEqual(db.one('SELECT count(*) n FROM rq_overview_snapshots')['n'],0)
  with self.assertRaises(snap.OverviewSnapshotNotReady) as error:q.overview_snapshot()
  self.assertEqual(error.exception.statistics_snapshot['refresh_state'],'FAILED');self.assertTrue(error.exception.statistics_snapshot['last_failure'])
  again=snap.ensure_refresh_job(sql_fingerprint=self.fp,force=True);self.assertFalse(again['queued']);self.assertEqual(again['job']['id'],queued['job']['id'])
  self.assertIsNone(worker.claim())
 def test_actual_schedule_registers_one_durable_refresh_without_other_scope_effects(self):
  with ExitStack() as st:
   st.enter_context(patch('wi_channels.sync_status'))
   st.enter_context(patch('wi_quality_schedule.schedule_quality_incremental'))
   st.enter_context(patch('wi_runtime.schedule_scope'))
   st.enter_context(patch('wi_runtime.settle_nonfetch_shards'))
   st.enter_context(patch('wi_official_fallback.seed_snapshot_jobs',return_value={'queued':0}))
   st.enter_context(patch('wi_official_fallback.seed_catalog_refresh_jobs',return_value={'queued':0}))
   st.enter_context(patch('wi_industry_store.schedule_incremental'))
   old=worker.LAST_SCOPE_SCHEDULE
   try:
    worker.LAST_SCOPE_SCHEDULE=0;worker.schedule();worker.LAST_SCOPE_SCHEDULE=0;worker.schedule()
   finally:worker.LAST_SCOPE_SCHEDULE=old
  rows=db.rows('SELECT * FROM jobs');self.assertEqual(len(rows),1);self.assertEqual(rows[0]['kind'],snap.KIND);self.assertEqual(rows[0]['status'],'queued');self.assertEqual(rows[0]['max_attempts'],2)
if __name__=='__main__':unittest.main()
