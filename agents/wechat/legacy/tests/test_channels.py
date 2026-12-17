"""Channel accounting and recovery regressions, isolated PostgreSQL only."""
import json
import os
import sys
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone,timedelta
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_channels as channels


class ChannelPureTests(unittest.TestCase):
    def test_actual_platform_verification_is_not_quota_or_login_claim(self):
        self.assertEqual(channels.classify(200,-2041),'AUTH_REQUIRED')
        self.assertEqual(channels.classify(429),'RATE_LIMITED')
        self.assertEqual(channels.classify(401),'AUTH_REQUIRED')
        self.assertEqual(channels.classify(category='local_quota'),'QUOTA_EXHAUSTED')
        self.assertEqual(channels.classify(200,123),'DEGRADED')
        self.assertEqual(channels.classify(200,category='parse_error'),'DEGRADED')

    def test_retry_after_is_not_invented_or_advanced(self):
        stamp=datetime(2026,11,3,5,tzinfo=timezone.utc)
        self.assertEqual(channels.retry_deadline('120',stamp),stamp+timedelta(seconds=120))
        self.assertEqual(channels.retry_deadline('Tue, 03 Nov 2026 05:03:00 GMT',stamp),stamp+timedelta(seconds=180))
        self.assertIsNone(channels.retry_deadline(None,stamp))
        self.assertIsNone(channels.retry_deadline('not-a-deadline',stamp))
        self.assertIsNone(channels.retry_deadline(-1,stamp))
        self.assertIsNone(channels.retry_deadline('9'*500,stamp))

    def test_daily_reset_is_fixed_beijing_midnight(self):
        stamp=datetime(2026,11,3,17,tzinfo=timezone.utc)
        self.assertEqual(channels.reset_at(stamp).isoformat(),'2026-11-05T00:00:00+08:00')

    def test_evidence_redacts_keys_and_authorization_text(self):
        value=channels.sanitize({'Authorization':'Bearer private','cookie':'private','http_status':429,
                                'message':'Bearer hidden-token token=not-public'})
        self.assertNotIn('Authorization',value)
        self.assertNotIn('cookie',value)
        self.assertNotIn('hidden-token',value['message'])
        self.assertNotIn('not-public',value['message'])

    def test_channel_routing_keeps_local_processing_unmetered(self):
        self.assertEqual(channels.channel_for_job({'kind':'weread_read','payload':{}}),'weread')
        self.assertEqual(channels.channel_for_job({'kind':'acquire','payload':{'source_kind':'official'}}),'official_articles')
        self.assertEqual(channels.channel_for_job({'kind':'extract','payload':{}}),'local_processing')


class DailyBudgetOverrideTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.root=Path(self.folder.name)
        self.root_patch=patch.object(db,'ROOT',self.root);self.root_patch.start()
        self.env_patch=patch.dict(os.environ,{'WI_AUTHORIZED_API_DAILY_LIMIT':'0'});self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop();self.root_patch.stop();self.folder.cleanup()

    def limits_at(self,configuration,moment):
        (self.root/'delivery_config.json').write_text(json.dumps(configuration),encoding='utf-8')
        with patch.object(channels,'now',return_value=moment):
            return channels._limits()

    def test_dated_allowance_expires_at_beijing_midnight_without_changing_defaults(self):
        configuration={'daily_channel_budgets':{'2026-11-03':{'official_articles':1000}}}
        today=self.limits_at(configuration,datetime(2026,11,3,15,59,tzinfo=timezone.utc))
        tomorrow=self.limits_at(configuration,datetime(2026,11,3,16,0,tzinfo=timezone.utc))
        self.assertEqual(today['official_articles'],1000)
        self.assertEqual(tomorrow['official_articles'],600)
        for channel in channels.POLICIES:
            if channel!='official_articles':self.assertEqual(today[channel],tomorrow[channel])

    def test_dated_allowance_falls_back_to_explicit_permanent_channel_setting(self):
        configuration={'channel_budgets':{'official_articles':650},
                       'daily_channel_budgets':{'2026-11-03':{'official_articles':{'daily_limit':1000}}}}
        self.assertEqual(self.limits_at(configuration,datetime(2026,11,3,0,tzinfo=timezone.utc))['official_articles'],1000)
        self.assertEqual(self.limits_at(configuration,datetime(2026,11,4,0,tzinfo=timezone.utc))['official_articles'],650)

    def test_dated_local_budget_cannot_expand_provider_contract_or_unmetered_channels(self):
        configuration={'daily_channel_budgets':{'2026-11-03':{
            'official_articles':1000,'authorized_api':100000,'manual_archive':100,'local_processing':100,
            'unknown_channel':100}}}
        result=self.limits_at(configuration,datetime(2026,11,3,0,tzinfo=timezone.utc))
        self.assertEqual(result['official_articles'],1000)
        self.assertEqual(result['authorized_api'],0)
        self.assertIsNone(result['manual_archive'])
        self.assertIsNone(result['local_processing'])
        self.assertNotIn('unknown_channel',result)
        with patch.dict(os.environ,{'WI_AUTHORIZED_API_DAILY_LIMIT':'7'}):
            self.assertEqual(self.limits_at(configuration,datetime(2026,11,3,0,tzinfo=timezone.utc))['authorized_api'],7)

    def test_invalid_dated_limits_do_not_replace_default_or_create_unbounded_budget(self):
        for candidate in (True,False,-1,1000.5,float('inf'),float('nan'),'1000',2147483648,None):
            with self.subTest(candidate=candidate):
                configuration={'daily_channel_budgets':{'2026-11-03':{'official_articles':candidate}}}
                result=self.limits_at(configuration,datetime(2026,11,3,0,tzinfo=timezone.utc))
                self.assertEqual(result['official_articles'],600)


class ChannelDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous_schema=db.SCHEMA
        db.SCHEMA='wi_test_'+uuid.uuid4().hex
        cls.schema=db.SCHEMA
        db.migrate()
        db.one('''INSERT INTO scope_versions(version_id,scope_hash,version_kind,historical_start,historical_end,
            incremental_start,registry_sha256,requirement_sha256,source_manifest)
            VALUES('channel-test','channel-test','FROZEN','2024-11-03 00:00+08','2026-11-03 00:00+08',
            '2026-11-03 00:00+08','registry','requirement','{}') RETURNING version_id''')
        db.one('''INSERT INTO scope_members(id,scope_version,member_key,subject,subject_group,applicability,
            identity_status,collection_channel,snapshot)
            VALUES('channel-member','channel-test','test','合成渠道','测试','official_supplement',
            'UNCONFIRMED','official','{}') RETURNING id''')

    @classmethod
    def tearDownClass(cls):db.SCHEMA=cls.previous_schema

    def setUp(self):
        self.assertEqual(db.SCHEMA,self.schema)
        with db.connection() as conn:
            conn.execute('''TRUNCATE channel_events,channel_budget_imports,channel_budget_counters,
              channel_host_budget_counters,channel_host_holds,collection_channels,
              channel_authorization_probes,source_identity_observations,runtime_state,jobs RESTART IDENTITY CASCADE''')
        self.folder=tempfile.TemporaryDirectory()
        self.fake_root=Path(self.folder.name)
        self.root_patch=patch.object(db,'ROOT',self.fake_root);self.root_patch.start()
        self.env_patch=patch.dict(os.environ,{'WI_IDENTITY_HOST_DAILY_PAGE_BUDGET':'24'},clear=False);self.env_patch.start()
        self.limits({'official_articles':600,'official_identity':100})
        channels.ensure_channels()

    def tearDown(self):
        self.env_patch.stop();self.root_patch.stop();self.folder.cleanup()

    def limits(self,values):
        (self.fake_root/'delivery_config.json').write_text(json.dumps({'channel_budgets':values}),encoding='utf-8')

    def old(self,used):
        day=channels.now().astimezone(channels.BJ).date()
        db.one('INSERT INTO runtime_state(key,value) VALUES(%s,%s) RETURNING key',
               ('public-request-budget:'+day.isoformat(),db.Jsonb({'used':used,'limit':600})))

    def observation(self,host):
        db.one('''INSERT INTO source_identity_observations(id,member_id,scope_version,state,request_url,request_sent)
            VALUES(%s,'channel-member','channel-test','NO_ACCOUNT_LINK_OBSERVED',%s,true) RETURNING id''',
            (db.uid(),'https://'+host+'/news'))

    def test_atomic_quota_admission_never_overspends(self):
        self.limits({'official_articles':3})
        def request(_):
            try:channels.consume_request('official_articles',host='example.org');return 'allowed'
            except channels.ChannelBlocked as exc:return exc.channel_state
        with ThreadPoolExecutor(max_workers=6) as pool:results=list(pool.map(request,range(10)))
        self.assertEqual(results.count('allowed'),3)
        self.assertEqual(results.count('QUOTA_EXHAUSTED'),7)
        counter=db.one("SELECT * FROM channel_budget_counters WHERE channel_id='official_articles'")
        self.assertEqual(counter['used'],3)

    def test_ready_body_is_not_starved_by_older_catalog_discovery(self):
        import wi_worker
        for index in range(4):
            db.enqueue('official_snapshot_discover',{'channel_id':'local_processing'},'synthetic-catalog-'+str(index))
        body=db.enqueue('acquire',{'url':'https://example.test/article/a','source_kind':'official'},'synthetic-body')
        claimed=wi_worker.claim()
        self.assertEqual(claimed['id'],body['id'])
        self.assertEqual(claimed['kind'],'acquire')

    def test_blocked_request_does_not_charge_global_or_host_counter(self):
        self.limits({'official_identity':2})
        with patch.dict(os.environ,{'WI_IDENTITY_HOST_DAILY_PAGE_BUDGET':'1'}):
            channels.consume_request('official_identity',host='a.example')
            with self.assertRaises(channels.ChannelBlocked):channels.consume_request('official_identity',host='a.example')
            channels.consume_request('official_identity',host='b.example')
        self.assertEqual(db.one("SELECT used FROM channel_budget_counters WHERE channel_id='official_identity'")['used'],2)
        self.assertEqual(db.one("SELECT used FROM channel_host_budget_counters WHERE host='a.example'")['used'],1)

    def test_legacy_import_is_conservative_idempotent_and_preserves_old_counter(self):
        self.old(6);self.observation('a.example');self.observation('a.example')
        day=channels.now().astimezone(channels.BJ).date()
        db.one('INSERT INTO runtime_state(key,value) VALUES(%s,%s) RETURNING key',
               ('identity-host-budget:'+day.isoformat()+':a.example',db.Jsonb({'used':24,'limit':24})))
        imported=channels.bootstrap_legacy_budget()
        self.assertEqual(imported['allocations']['official_articles'],4)
        self.assertEqual(imported['allocations']['official_identity'],2)
        self.assertEqual(imported['method'],'CONSERVATIVE_REMAINDER_RESERVATION')
        self.assertIsNone(channels.bootstrap_legacy_budget())
        self.assertEqual(db.one("SELECT used FROM channel_host_budget_counters WHERE host='a.example'")['used'],2)
        self.assertEqual(db.one('SELECT value FROM runtime_state WHERE key=%s',('public-request-budget:'+day.isoformat(),))['value']['used'],6)
        self.assertEqual(db.one("SELECT used FROM channel_budget_counters WHERE channel_id='official_articles'")['used'],4)

    def test_exact_baseline_reconciles_509_and_91_without_reset(self):
        self.old(600)
        for _ in range(91):self.observation('archive.example')
        baseline={'observed_at':channels.now().isoformat(),'database':{'schema':db.SCHEMA,'job_states':[
          {'kind':'acquire','status':'completed','business_state':'PARTIAL','attempts':1},
          {'kind':'acquire','status':'completed','business_state':'COMPLETED','attempts':169},
          {'kind':'acquire','status':'partial','business_state':'PARTIAL','attempts':338},
          {'kind':'acquire','status':'failed','business_state':'FAILED','attempts':2},
          {'kind':'acquire','status':'paused_budget','business_state':'PAUSED_BUDGET','attempts':45},
          {'kind':'source_identity','status':'partial','business_state':'PARTIAL','attempts':63},
          {'kind':'source_identity','status':'blocked','business_state':'BLOCKED','attempts':26},
          {'kind':'source_identity','status':'failed','business_state':'FAILED','attempts':2}]}}
        folder=self.fake_root/'acceptance/channel-repair';folder.mkdir(parents=True)
        (folder/'baseline.json').write_text(json.dumps(baseline),encoding='utf-8')
        value=channels.bootstrap_legacy_budget()
        self.assertEqual(value['method'],'RECONCILED_ADMITTED_ATTEMPTS')
        self.assertEqual(value['allocations'],{'official_articles':509,'official_identity':91,'weread':0})
        rows={r['channel_id']:r for r in channels.status_rows()}
        self.assertEqual(rows['official_articles']['remaining'],91)
        self.assertEqual(rows['official_identity']['remaining'],9)

    def test_one_host_rate_limit_does_not_stop_other_sites_or_local_work(self):
        channels.record_http_result('official_articles',429,retry_after='120',host='a.example')
        with self.assertRaises(channels.ChannelBlocked) as blocked:channels.consume_request('official_articles','a.example')
        self.assertEqual(blocked.exception.channel_state,'RATE_LIMITED')
        channels.consume_request('official_articles','b.example')
        channels.record_http_result('official_articles',200,'text/html',host='b.example')
        self.assertEqual(db.one("SELECT state FROM collection_channels WHERE channel_id='official_articles'")['state'],'READY')
        self.assertFalse(channels.consume_request('local_processing')['metered'])

    def test_missing_retry_after_never_automatically_retries(self):
        channels.record_http_result('official_articles',429,host='a.example')
        row=db.one("SELECT * FROM channel_host_holds WHERE host='a.example'")
        self.assertIsNone(row['retry_at'])
        with self.assertRaises(channels.ChannelBlocked):channels.consume_request('official_articles','a.example')

    def test_auth_does_not_expire_just_because_time_passed(self):
        channels.set_state('weread','AUTH_REQUIRED','需要本人验证',retry_at=channels.now()-timedelta(days=2))
        with self.assertRaises(channels.ChannelBlocked):channels.consume_request('weread')
        self.assertFalse(db.one("SELECT used FROM channel_budget_counters WHERE channel_id='weread'"))

    def test_actual_admission_counts_network_attempts_but_quota_denial_does_not(self):
        self.limits({'official_articles':1})
        job=db.enqueue('acquire',{'url':'https://example.org/article'},'attempt-test')
        token=channels.CURRENT_JOB.set(job['id'])
        try:
            channels.consume_request('official_articles')
            with self.assertRaises(channels.ChannelBlocked):channels.consume_request('official_articles')
        finally:channels.CURRENT_JOB.reset(token)
        self.assertEqual(db.one('SELECT network_attempts FROM jobs WHERE id=%s',(job['id'],))['network_attempts'],1)

    def test_resume_skips_unready_auth_before_limit_and_preserves_checkpoint(self):
        channels.set_state('weread','AUTH_REQUIRED','需要本人验证')
        channels.set_state('official_articles','READY','真实官网已验证')
        for i in range(5):
            job=db.enqueue('weread_read',{'review_id':str(i)},'auth-'+str(i))
            channels.mark_job_blocked(job['id'],channels.ChannelBlocked('weread','AUTH_REQUIRED'))
        payload={'url':'https://example.org/news','account_id':'frozen-id','offset':80,'month':'2025-01'}
        job=db.enqueue('acquire',payload,'resume-original')
        channels.mark_job_blocked(job['id'],channels.ChannelBlocked('official_articles','QUOTA_EXHAUSTED'))
        result=channels.resume_eligible_jobs(limit=1)
        self.assertEqual(result['job_ids'],[job['id']])
        self.assertEqual(db.one('SELECT payload FROM jobs WHERE id=%s',(job['id'],))['payload'],payload)

    def test_resumer_admits_only_remaining_quota_jobs(self):
        self.limits({'official_identity':2});channels.ensure_channels()
        channels.set_state('official_identity','READY','真实检查通过')
        for i in range(5):
            job=db.enqueue('source_identity',{'account_id':str(i)},'quota-'+str(i))
            channels.mark_job_blocked(job['id'],channels.ChannelBlocked('official_identity','QUOTA_EXHAUSTED'))
        self.assertEqual(channels.resume_eligible_jobs()['resumed'],2)

    def test_legacy_exhausted_claims_resume_to_claimable_checkpoint_without_resetting_network_total(self):
        import wi_worker
        channels.set_state('official_articles','READY','真实响应可用')
        payload={'url':'https://example.org/entry','offset':80,'month':'2025-03'}
        job=db.enqueue('acquire',payload,'exhausted-admission')
        db.one("UPDATE jobs SET attempts=max_attempts,network_attempts=0 WHERE id=%s RETURNING id",(job['id'],))
        channels.mark_job_blocked(job['id'],channels.ChannelBlocked('official_articles','QUOTA_EXHAUSTED',admission_blocked=True))
        self.assertEqual(channels.resume_eligible_jobs()['job_ids'],[job['id']])
        claimed=wi_worker.claim()
        self.assertEqual(claimed['id'],job['id'])
        self.assertEqual(claimed['payload'],payload)
        self.assertEqual(claimed['attempts'],1)
        self.assertEqual(claimed['network_attempts'],0)

    def test_rate_probe_with_maximum_real_network_attempts_never_requeues(self):
        channels.set_state('official_articles','READY','真实响应可用')
        job=db.enqueue('acquire',{'url':'https://example.org/entry'},'max-rate')
        db.one("UPDATE jobs SET attempts=max_attempts,network_attempts=max_attempts WHERE id=%s RETURNING id",(job['id'],))
        channels.mark_job_blocked(job['id'],channels.ChannelBlocked('official_articles','RATE_LIMITED',retry_at=channels.now()-timedelta(seconds=1)))
        self.assertEqual(channels.resume_eligible_jobs()['resumed'],0)

    def test_rate_admission_denial_refunds_claim_and_keeps_real_network_total(self):
        job=db.enqueue('acquire',{'url':'https://example.org/entry'},'rate-denial')
        db.one("UPDATE jobs SET attempts=2,network_attempts=1 WHERE id=%s RETURNING id",(job['id'],))
        channels.mark_job_blocked(job['id'],channels.ChannelBlocked('official_articles','RATE_LIMITED',admission_blocked=True))
        saved=db.one('SELECT attempts,network_attempts FROM jobs WHERE id=%s',(job['id'],))
        self.assertEqual(saved,{'attempts':1,'network_attempts':1})

    def test_http_rate_deadline_uses_response_time_not_reconciliation_time(self):
        observed=channels.now()-timedelta(seconds=30)
        result=channels.record_http_result('weread',429,'application/json',retry_after=120,observed_at=observed.isoformat())
        self.assertEqual(result['retry_at'],observed+timedelta(seconds=120))

    def test_credentials_presence_cannot_promote_unknown_channel_to_ready(self):
        with patch('wi_weread.status',return_value={'ready':True,'configured':True,'web_ready':True,'last_success':{}}):
            channels.sync_status()
        self.assertEqual(db.one("SELECT state FROM collection_channels WHERE channel_id='weread'")['state'],'UNKNOWN')

    def test_only_local_quota_holds_reset_at_their_actual_deadline(self):
        past=channels.now()-timedelta(seconds=1)
        channels.set_state('official_identity','QUOTA_EXHAUSTED','本地预算',evidence={'quota_origin':'LOCAL_POLICY'},retry_at=past)
        channels.set_state('authorized_api','QUOTA_EXHAUSTED','供应商预算',evidence={'quota_origin':'PROVIDER_CONTRACT'},retry_at=past)
        with patch('wi_weread.status',return_value={}),patch.dict(os.environ,{'WI_AUTHORIZED_API_AUTHORIZED':'1','WI_AUTHORIZED_API_URL':'https://provider.example/articles'}):
            channels.sync_status()
        self.assertEqual(db.one("SELECT state FROM collection_channels WHERE channel_id='official_identity'")['state'],'UNKNOWN')
        self.assertEqual(db.one("SELECT state FROM collection_channels WHERE channel_id='authorized_api'")['state'],'QUOTA_EXHAUSTED')

    def test_rate_limit_retries_only_after_deadline_and_one_probe(self):
        channels.set_state('official_articles','READY','官网通道正常')
        deadline=channels.now()+timedelta(minutes=2)
        channels.set_state('official_articles','RATE_LIMITED','服务端限流',retry_at=deadline,scope_key='a.example')
        jobs=[]
        for i in range(3):
            job=db.enqueue('acquire',{'url':'https://a.example/'+str(i)},'rate-'+str(i));jobs.append(job)
            channels.mark_job_blocked(job['id'],channels.ChannelBlocked('official_articles','RATE_LIMITED',retry_at=deadline,host='a.example'))
        self.assertEqual(channels.resume_eligible_jobs()['resumed'],0)
        db.one("UPDATE channel_host_holds SET retry_at=now()-interval '1 second' WHERE host='a.example' RETURNING host")
        # The per-job checkpoint deadline is independent of the shared host
        # hold. Expiring only one must never permit an early request.
        self.assertEqual(channels.resume_eligible_jobs()['resumed'],0)
        with db.connection() as conn:
            conn.execute("UPDATE jobs SET resume_after=now()-interval '1 second' WHERE channel_scope='a.example'")
        self.assertEqual(channels.resume_eligible_jobs()['resumed'],1)
        channels.consume_request('official_articles','a.example')
        with self.assertRaises(channels.ChannelBlocked):channels.consume_request('official_articles','a.example')

    def test_changed_provider_configuration_gets_one_real_probe_without_pretending_recovery(self):
        self.limits({'authorized_api':4});channels.ensure_channels()
        channels.set_state('authorized_api','AUTH_REQUIRED','服务拒绝旧凭据')
        revision='a'*64
        with channels.authorization_probe('authorized_api',revision):
            channels.consume_request('authorized_api')
            self.assertEqual(db.one("SELECT state FROM collection_channels WHERE channel_id='authorized_api'")['state'],'AUTH_REQUIRED')
            channels.record_http_result('authorized_api',401,'application/json')
        with channels.authorization_probe('authorized_api',revision):
            with self.assertRaises(channels.ChannelBlocked):channels.consume_request('authorized_api')
        with channels.authorization_probe('authorized_api','b'*64):
            channels.consume_request('authorized_api')
            channels.record_http_result('authorized_api',200,'application/json')
        self.assertEqual(db.one("SELECT state FROM collection_channels WHERE channel_id='authorized_api'")['state'],'READY')

    def test_user_completed_verification_can_recheck_once_without_clearing_captcha_hold(self):
        channels.set_state('weread','AUTH_REQUIRED','官方验证未完成',evidence={'category':'verification_required','platform_code':-2041})
        with self.assertRaises(ValueError):
            with channels.user_verification_probe('weread','c'*64,user_attested=False):pass
        with channels.user_verification_probe('weread','c'*64,user_attested=True):
            channels.consume_request('weread')
            self.assertEqual(db.one("SELECT state FROM collection_channels WHERE channel_id='weread'")['state'],'AUTH_REQUIRED')
            channels.record_http_result('weread',200,'application/json',platform_code=-2041)
        with channels.user_verification_probe('weread','c'*64,user_attested=True):
            with self.assertRaises(channels.ChannelBlocked):channels.consume_request('weread')
        with self.assertRaises(channels.ChannelBlocked):channels.consume_request('weread')
        self.assertEqual(db.one("SELECT state FROM collection_channels WHERE channel_id='weread'")['state'],'AUTH_REQUIRED')

    def test_failed_initial_provider_probe_consumes_that_revision_once(self):
        self.limits({'authorized_api':4});channels.ensure_channels()
        with channels.authorization_probe('authorized_api','d'*64):
            channels.consume_request('authorized_api')
            channels.record_http_result('authorized_api',401,'application/json')
        with channels.authorization_probe('authorized_api','d'*64):
            with self.assertRaises(channels.ChannelBlocked):channels.consume_request('authorized_api')


if __name__=='__main__':unittest.main()
