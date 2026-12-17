"""Real PostgreSQL ownership separation; synthetic schema, no source requests."""
import threading,uuid
from unittest.mock import patch
from test_store import IsolatedPostgresTest
from psycopg.types.json import Jsonb
from rt_agent import history,monitor_store as ms,pipeline,store,worker


class WorkerOwnershipTests(IsolatedPostgresTest):
    def setUp(self):
        # Only prior synthetic legacy fixtures in this isolated schema are
        # settled; native fixtures remain present to keep every claim adversarial.
        store.one("UPDATE research_jobs j SET status='cancelled' WHERE scope->>'synthetic'='true' AND "+worker.NATIVE_TASK_EXCLUSION+" RETURNING id")
    def job(self,status='queued',provider='arxiv',mode='backfill',native=False):
        j=store.create_job(mode,{'provider':provider,'synthetic':True},{'daily_budget':True} if native else {'max_items':1,'max_seconds':10})
        store.one("UPDATE research_jobs SET status=%s,processing_role='legacy',next_run_at='2000-01-01',cursor=%s,checkpoint=%s,error=%s WHERE id=%s RETURNING id",
          (status,Jsonb({'SYNTHETIC_source_cursor':1}),Jsonb({'SYNTHETIC_saved_checkpoint':1}),Jsonb({'code':'SYNTHETIC_prior_error'}),j['id']))
        return store.job(j['id'])
    def native(self,status='queued',kind='pipeline',provider='arxiv',mode='backfill',queue_state='retry_wait'):
        j=self.job(status,provider,mode,True)
        with store.connection() as conn:
            if kind=='pipeline':
                conn.execute("INSERT INTO pipeline_queue(id,role,kind,identity_key,payload,state,cursor,error) VALUES(%s,'fulltext','acquire_candidate',%s,'{}',%s,%s,%s)",
                  (j['id'],'SYNTHETIC ownership:'+uuid.uuid4().hex,queue_state,Jsonb({'SYNTHETIC_native_checkpoint':2}),Jsonb({'code':'SYNTHETIC_native_retry'})))
            else:
                campaign=store.identifier()
                conn.execute("INSERT INTO historical_campaigns(id,identity_key,target_start,target_end,harvest_cutoff,earliest_datestamp,config,discovery) VALUES(%s,%s,'2024-11-03','2026-11-02','2026-11-04','2024-11-03','{}','{}')",(campaign,'SYNTHETIC ownership:'+uuid.uuid4().hex))
                conn.execute("INSERT INTO historical_partitions(id,campaign_id,identity_key,category,scope_type,set_spec,metadata_prefix,start_datestamp,end_datestamp,state,cursor) VALUES(%s,%s,%s,'cs.AI','core','cs:cs:AI','arXivRaw','2026-11-01','2026-11-02',%s,%s)",
                  (j['id'],campaign,'SYNTHETIC ownership:'+uuid.uuid4().hex,queue_state,Jsonb({'SYNTHETIC_native_checkpoint':2})))
        return store.job(j['id'])
    def test_native_retry_queued_and_scheduled_not_claimed_even_with_corrupt_role(self):
        for state in ('retry_wait','queued','scheduled'):
            native=self.native(state)
            before=store.job(native['id'])
            legacy=self.job()
            with patch.object(ms,'schedule_due'):
                self.assertEqual(legacy['id'],worker.claim('fulltext')['id'])
            self.assertEqual(before,store.job(native['id']))
    def test_all_legacy_role_claims_exclude_native_queue_ids(self):
        for role,provider,mode in [('legacy','arxiv','backfill'),('fulltext','arxiv','backfill'),('github','github_repository','continuous'),('incremental','arxiv_api','continuous')]:
            native=self.native('queued',provider=provider,mode=mode)
            before=store.job(native['id']);legacy=self.job(provider=provider,mode=mode)
            with patch.object(ms,'schedule_due'):
                self.assertEqual(legacy['id'],worker.claim(role)['id'])
            self.assertEqual(before,store.job(native['id']))
    def test_historical_partition_identity_excludes_legacy_claim(self):
        native=self.native('queued',kind='historical')
        before=store.job(native['id']);legacy=self.job()
        with patch.object(ms,'schedule_due'):
            self.assertEqual(legacy['id'],worker.claim('legacy')['id'])
        self.assertEqual(before,store.job(native['id']))
    def test_budget_paused_native_not_auto_resumed_normal_legacy_resumes(self):
        native=self.native('paused');legacy=self.job('paused')
        for j in (native,legacy):store.one("UPDATE research_jobs SET error=%s WHERE id=%s RETURNING id",(Jsonb({'code':'budget_boundary'}),j['id']))
        before=store.job(native['id'])
        with patch.object(ms,'schedule_due'):
            self.assertEqual(legacy['id'],worker.claim('legacy')['id'])
        self.assertEqual(before,store.job(native['id']))
    def test_manual_legacy_budget_pause_remains_paused(self):
        manual=self.job('paused')
        store.one("UPDATE research_jobs SET error=%s WHERE id=%s RETURNING id",(Jsonb({'code':'budget_boundary'}),manual['id']))
        store.event(manual['id'],'control','pause','SYNTHETIC user pause')
        eligible=self.job()
        with patch.object(ms,'schedule_due'):
            self.assertEqual(eligible['id'],worker.claim('legacy')['id'])
        self.assertEqual('paused',store.job(manual['id'])['status'])
    def test_legacy_startup_recovery_and_pulse_leave_native_jobs_and_actions(self):
        native=self.native('running');partition=self.native('running',kind='historical');legacy=self.job('running')
        for j in (native,partition):store.one("UPDATE research_jobs SET requested_action='pause',heartbeat='2025-01-01' WHERE id=%s RETURNING id",(j['id'],))
        before=[store.job(j['id']) for j in (native,partition)]
        worker.pulse_legacy_running();worker.recover_legacy_running()
        self.assertEqual(before,[store.job(j['id']) for j in (native,partition)])
        self.assertEqual('queued',store.job(legacy['id'])['status'])
    def test_stale_legacy_run_refuses_native_daily_budget_without_writes(self):
        for kind in ('pipeline','historical'):
            native=self.native('running',kind=kind);before=store.job(native['id'])
            events=store.one('SELECT count(*) n FROM job_events WHERE job_id=%s',(native['id'],))['n']
            with patch('rt_agent.acquisition.discover',side_effect=AssertionError('native must not enter legacy acquisition')):
                worker.run_job(native)
            self.assertEqual(before,store.job(native['id']))
            self.assertEqual(events,store.one('SELECT count(*) n FROM job_events WHERE job_id=%s',(native['id'],))['n'])
    def test_actual_pipeline_startup_recovers_own_queue_but_not_native_research_status(self):
        native=self.native('running',queue_state='running');partition=self.native('running',kind='historical',queue_state='running');legacy=self.job('running')
        for j in (native,partition,legacy):store.one("UPDATE research_jobs SET processing_role='fulltext',claimed_by='SYNTHETIC_old_role' WHERE id=%s RETURNING id",(j['id'],))
        before=[store.job(j['id']) for j in (native,partition)]
        stop=threading.Event();stop.set()
        # A separate advisory key avoids interfering with live worker leaders;
        # the startup function and all recovery SQL run unchanged in real PG.
        isolated_roles=['SYNTHETIC_LOCK_NAMESPACE']*(10000+int(uuid.uuid4().hex[:4],16))+['fulltext']
        with patch.object(pipeline,'ROLES',isolated_roles),patch.object(pipeline.threading,'Thread'):
            pipeline.loop('fulltext',stop)
        self.assertEqual(before,[store.job(j['id']) for j in (native,partition)])
        self.assertEqual('queued',store.job(legacy['id'])['status'])
        self.assertEqual('queued',store.one('SELECT state FROM pipeline_queue WHERE id=%s',(native['id'],))['state'])
