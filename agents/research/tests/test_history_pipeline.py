"""Synthetic integration fixtures verify durable flow, never corpus coverage."""
import copy
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
import sys
import uuid
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from rt_agent import arxiv_monitor,history,historical_api,monitor_store as ms,normalization,oai,pipeline,store,worker
from test_store import IsolatedPostgresTest,synthetic_document

_serial=40000


def paper(first='2025-11-03',**metadata):
    global _serial
    _serial+=1
    identifier='2511.'+str(_serial)
    return {'url':'https://arxiv.org/abs/'+identifier+'v1','kind':'paper',
      'title':'SYNTHETIC TEST autonomous agent method',
      'metadata':{'arxiv_id':identifier+'v1','canonical_arxiv_id':identifier,
        'first_submitted_at':first,'latest_version_at':'2026-11-03T01:00:00Z',
        'oai_datestamp':'2026-11-03','categories':['cs.AI'],'authors':[],
        'abstract':'SYNTHETIC metadata only; no full-text analysis.',
        'last_synced_at':'2026-10-01T01:00:00Z','synthetic':True,**metadata}}


class HistoricalPipelineTests(IsolatedPostgresTest):
    def test_busy_wait_jitter_preserves_checkpoint_retry_and_source_lower_bound(self):
        from rt_agent.acquisition import AcquisitionError
        campaign,part=self.partition();part['retry_count']=8
        part['cursor']={'resumption_token':'SYNTHETIC_KEPT_TOKEN'}
        store.one('UPDATE historical_partitions SET retry_count=8,cursor=%s WHERE id=%s RETURNING id',(Jsonb(part['cursor']),part['id']))
        with patch.object(oai,'fetch_page',side_effect=AcquisitionError('SYNTHETIC lock contention',code='provider_busy',retry_after=20)),patch('rt_agent.provider_wait.random.uniform',return_value=2.75):
            history.harvest(part)
        row=store.one('SELECT *,extract(epoch FROM next_run_at-now()) delay FROM historical_partitions WHERE id=%s',(part['id'],))
        self.assertEqual(8,row['retry_count']);self.assertEqual(part['cursor'],row['cursor'])
        self.assertGreater(row['delay'],21);self.assertLessEqual(row['delay'],22.75)
        self.assertEqual('retry_wait',row['state'])

    def test_oai_preflight_cooldown_preserves_retry_and_checkpoint(self):
        from rt_agent.acquisition import AcquisitionError
        campaign,part=self.partition();part['retry_count']=8
        store.one('UPDATE historical_partitions SET retry_count=8 WHERE id=%s RETURNING id',(part['id'],))
        with patch.object(oai,'fetch_page',side_effect=AcquisitionError('SYNTHETIC local cooldown',code='rate_limited',retry_after=45,request_started=False)):
            history.harvest(part)
        row=store.one('SELECT *,extract(epoch FROM next_run_at-now()) delay FROM historical_partitions WHERE id=%s',(part['id'],))
        self.assertEqual(8,row['retry_count']);self.assertEqual({},row['cursor'])
        self.assertGreater(row['delay'],35);self.assertLessEqual(row['delay'],45)
        self.assertEqual('retry_wait',row['state'])
    def test_oai_actual_http_limit_counts_a_failed_network_attempt(self):
        from rt_agent.acquisition import AcquisitionError
        campaign,part=self.partition()
        with patch.object(oai,'fetch_page',side_effect=AcquisitionError('SYNTHETIC actual HTTP429',code='rate_limited',retry_after=60,request_started=True)):
            history.harvest(part)
        row=store.one('SELECT * FROM historical_partitions WHERE id=%s',(part['id'],))
        self.assertEqual(1,row['retry_count']);self.assertEqual({},row['cursor']);self.assertEqual('rate_limited',row['error']['code'])

    def test_explicit_publisher_month_survives_empty_exact_date(self):
        candidate={'url':'https://example.org/research/month-'+uuid.uuid4().hex,'kind':'research_output',
          'title':'SYNTHETIC research preview','metadata':{'publication_date':'2026-07','publication_date_precision':'month'}}
        saved=self.saved(candidate)
        normalization.save_classification(saved['candidate_id'],saved['version_id'],candidate)
        state=store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s',(saved['candidate_id'],))
        self.assertEqual('month',state['date_precision']);self.assertIsNone(state['first_submitted_at']);self.assertIsNone(state['index_date'])
        self.assertEqual(date(2026,7,1),state['date_lower_bound']);self.assertEqual(date(2026,7,31),state['date_upper_bound'])

    def test_database_deadlock_does_not_quarantine_or_advance_metadata(self):
        from psycopg.errors import DeadlockDetected
        job=self.new_job()
        task=self.queue('normalization','metadata_page',{'job_id':job['id'],'candidates':[paper()]})
        before=store.one("SELECT count(*) n FROM pipeline_queue WHERE kind='parse_quarantine'")['n']
        with patch.object(ms,'save_page',side_effect=DeadlockDetected('SYNTHETIC transient contention')):
            pipeline.process(task)
        after=self.task(task['id'])
        self.assertEqual('retry_wait',after['state']);self.assertEqual({},after['cursor'])
        self.assertEqual(before,store.one("SELECT count(*) n FROM pipeline_queue WHERE kind='parse_quarantine'")['n'])

    def test_continuing_pages_yield_to_older_due_tasks(self):
        role='SYNTHETIC_fair_'+uuid.uuid4().hex
        with store.connection() as conn:
            first=history.enqueue(conn,role,'page','fair-first:'+role,{})
            second=history.enqueue(conn,role,'page','fair-second:'+role,{})
            conn.execute("UPDATE pipeline_queue SET next_run_at=now()-interval '2 minutes' WHERE id=%s",(first,))
            conn.execute("UPDATE pipeline_queue SET next_run_at=now()-interval '1 minute' WHERE id=%s",(second,))
        claimed=history.claim_pipeline(role,'SYNTHETIC')
        self.assertEqual(first,claimed['id'])
        history.task_update(claimed,'queued',{'offset':1000})
        self.assertEqual(second,history.claim_pipeline(role,'SYNTHETIC')['id'])

    def setUp(self):
        # Retain earlier synthetic records while keeping their queued work out
        # of subsequent claim tests. No production schema is ever selected.
        store.one("UPDATE research_jobs SET next_run_at=now()+interval '100 days' RETURNING id")
        store.one("UPDATE historical_partitions SET next_run_at=now()+interval '100 days' RETURNING id")

    def partition(self):
        campaign_id=store.identifier();partition_id=store.identifier()
        campaign=store.one('''INSERT INTO historical_campaigns(id,identity_key,target_start,target_end,
           harvest_cutoff,earliest_datestamp,config,discovery) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
          (campaign_id,uuid.uuid4().hex,history.START,history.END,'2026-11-03','2007-05-23',
           Jsonb({'synthetic':True,'core':['cs.AI']}),Jsonb({'synthetic':True})))
        store.one('''INSERT INTO historical_partitions(id,campaign_id,identity_key,category,scope_type,
          set_spec,metadata_prefix,start_datestamp,end_datestamp)
          VALUES(%s,%s,%s,'cs.AI','core','cs:cs:AI','arXiv','2026-11-01','2026-11-03') RETURNING id''',
          (partition_id,campaign_id,uuid.uuid4().hex))
        part=history.claim_partition('historical','SYNTHETIC_TEST')
        self.assertEqual(partition_id,part['id'])
        return campaign,part

    def found(self,candidates=None,exhausted=False,cursor=None,**changes):
        result={'candidates':candidates if candidates is not None else [paper()],
          'cursor':cursor if cursor is not None else {'resumption_token':'SYNTHETIC_NEXT'},
          'exhausted':exhausted,'raw_sha256':uuid.uuid4().hex,'raw_path':'SYNTHETIC_TEST/raw.xml',
          'source_url':'https://oaipmh.arxiv.org/oai?verb=ListRecords',
          'coverage':{'response_date':'2026-11-03T08:00:00Z','source_total':None,'raw_record_count':1},
          'unparsed_records':[],'deleted_records':[],'unmatched':[]}
        result.update(changes)
        return result

    def queue(self,role,kind,payload,cursor=None):
        with store.connection() as conn:
            task_id=history.enqueue(conn,role,kind,'SYNTHETIC:'+uuid.uuid4().hex,payload)
        if cursor:
            store.one('UPDATE pipeline_queue SET cursor=%s WHERE id=%s RETURNING id',(Jsonb(cursor),task_id))
        return store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task_id,))

    def task(self,task_id):
        return store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task_id,))

    def saved(self,candidate):
        job=self.new_job()
        return ms.save_page(job,{'candidates':[candidate]})[0]

    def legacy_audit(self):
        campaign,_=self.partition();aid=store.identifier()
        old={'coverage':{'endpoint':'https://export.arxiv.org/api/query?SYNTHETIC-2359',
             'total_reported':1,'raw_sha256':'a'*64,'raw_path':'SYNTHETIC/legacy.xml',
             'unparsed_entries':[]},'source_ids':['2411.00001'],'fetched_at':'2025-01-01T00:00:00Z'}
        store.one('''INSERT INTO coverage_audits(id,campaign_id,category,sample_start,sample_end,state,
          source_total,source_ids,missing_ids,cursor,source_evidence,checked_at)
          VALUES(%s,%s,'cs.AI','2024-11-03','2024-11-03','verified',1,%s,'[]',%s,%s,now()) RETURNING id''',
          (aid,campaign['id'],Jsonb(['2411.00001']),Jsonb({'start':100,'scope_key':'SYNTHETIC-legacy'}),Jsonb([old])))
        task=self.queue('linking','coverage_audit',{'audit_id':aid},{'start':100,'scope_key':'SYNTHETIC-legacy'})
        return aid,task,old

    def audit_page(self,ids,total,*,exhausted,cursor,policy=None,unparsed=None):
        return {'candidates':[{'metadata':{'canonical_arxiv_id':value}} for value in ids],
          'cursor':cursor,'exhausted':exhausted,'coverage':{'total_reported':total,
            'calendar_date_policy':policy or arxiv_monitor.DATE_SCOPE_POLICY,
            'raw_sha256':ms.digest([ids,total,cursor]),'raw_path':'SYNTHETIC/new-reference.xml',
            'endpoint':'https://export.arxiv.org/api/query?SYNTHETIC-half-open',
            'unparsed_entries':unparsed or []}}

    def test_audit_policy_refresh_resets_cursor_and_keeps_original_source_evidence(self):
        aid,task,old=self.legacy_audit()
        before=store.one('SELECT count(*) n FROM research_candidates')['n']
        found=self.audit_page([],0,exhausted=True,cursor={'start':0,'scope_key':'SYNTHETIC-v2'})
        with patch.object(arxiv_monitor,'discover',return_value=found) as discover:
            history.audit(task)
        self.assertEqual({},discover.call_args.args[1])
        current=store.one('SELECT * FROM coverage_audits WHERE id=%s',(aid,))
        self.assertEqual(old,current['source_evidence'][0]);self.assertEqual(2,len(current['source_evidence']))
        self.assertEqual(2,current['source_evidence'][1]['reference_generation'])
        self.assertTrue(current['source_evidence'][1]['previous_reference_retained'])
        self.assertEqual([],current['source_ids']);self.assertEqual(0,current['source_total'])
        self.assertEqual('verified',current['state'])
        self.assertEqual('completed',self.task(task['id'])['state'])
        self.assertEqual(before,store.one('SELECT count(*) n FROM research_candidates')['n'])

    def test_audit_refreshed_generation_pages_accumulate_without_old_ids_or_evidence_loss(self):
        aid,task,old=self.legacy_audit()
        first=self.audit_page(['2411.00002'],2,exhausted=False,cursor={'start':1,'scope_key':'SYNTHETIC-v2'})
        second=self.audit_page(['2411.00003'],2,exhausted=True,cursor={'start':2,'scope_key':'SYNTHETIC-v2'})
        with patch.object(arxiv_monitor,'discover',side_effect=[first,second]) as discover:
            history.audit(task)
            next_task=self.task(task['id'])
            self.assertEqual(first['cursor'],next_task['cursor'])
            history.audit(next_task)
        self.assertEqual({},discover.call_args_list[0].args[1])
        self.assertEqual(first['cursor'],discover.call_args_list[1].args[1])
        row=store.one('SELECT * FROM coverage_audits WHERE id=%s',(aid,))
        self.assertEqual(['2411.00002','2411.00003'],row['source_ids'])
        self.assertEqual(row['source_ids'],row['missing_ids'])
        self.assertEqual(old,row['source_evidence'][0]);self.assertEqual(3,len(row['source_evidence']))
        self.assertEqual([2,2],[e['reference_generation'] for e in row['source_evidence'][1:]])
        self.assertEqual('gaps_found',row['state']);self.assertEqual('retry_wait',self.task(task['id'])['state'])
        self.assertEqual(2,row['source_total'])

    def test_audit_old_policy_response_cannot_verify_a_refreshed_reference(self):
        aid,task,old=self.legacy_audit()
        response=self.audit_page([],0,exhausted=True,cursor={},policy='SYNTHETIC-old-policy')
        with patch.object(arxiv_monitor,'discover',return_value=response):history.audit(task)
        row=store.one('SELECT * FROM coverage_audits WHERE id=%s',(aid,))
        self.assertEqual('unverifiable_reference',row['state'])
        self.assertEqual(old,row['source_evidence'][0])
        self.assertEqual('retry_wait',self.task(task['id'])['state'])

    def test_audit_new_generation_parse_failure_is_not_hidden_by_later_clean_page(self):
        aid,task,old=self.legacy_audit()
        first=self.audit_page([],0,exhausted=False,cursor={'start':1},unparsed=[{'synthetic':'bad-entry'}])
        second=self.audit_page([],0,exhausted=True,cursor={'start':2})
        with patch.object(arxiv_monitor,'discover',side_effect=[first,second]):
            history.audit(task);history.audit(self.task(task['id']))
        row=store.one('SELECT * FROM coverage_audits WHERE id=%s',(aid,))
        self.assertEqual('unverifiable_reference',row['state'])
        self.assertEqual(old,row['source_evidence'][0])
        self.assertTrue(row['source_evidence'][1]['coverage']['unparsed_entries'])

    def current_audit(self):
        aid,task,old=self.legacy_audit()
        current={**old,'coverage':{**old['coverage'],'calendar_date_policy':arxiv_monitor.DATE_SCOPE_POLICY},'reference_generation':2}
        store.one("UPDATE coverage_audits SET source_evidence=%s,cursor='{}' WHERE id=%s RETURNING id",(Jsonb([current]),aid))
        store.one("UPDATE pipeline_queue SET cursor='{}' WHERE id=%s RETURNING id",(task['id'],))
        return aid,self.task(task['id']),current

    def test_explicit_current_policy_audit_refresh_resumes_without_old_ids(self):
        aid,task,old=self.current_audit()
        store.one("UPDATE pipeline_queue SET payload=payload||%s WHERE id=%s RETURNING id",(Jsonb({'reference_generation':3}),task['id']))
        first=self.audit_page(['2411.91001'],2,exhausted=False,cursor={'start':1,'scope_key':'SYNTHETIC-current'})
        second=self.audit_page(['2411.91002'],2,exhausted=True,cursor={'start':2,'scope_key':'SYNTHETIC-current'})
        with patch.object(arxiv_monitor,'discover',side_effect=[first,second]) as discover:
            history.audit(self.task(task['id']));history.audit(self.task(task['id']))
        row=store.one('SELECT * FROM coverage_audits WHERE id=%s',(aid,))
        self.assertEqual({},discover.call_args_list[0].args[1]);self.assertEqual(first['cursor'],discover.call_args_list[1].args[1])
        self.assertEqual(old,row['source_evidence'][0]);self.assertEqual([3,3],[e['reference_generation'] for e in row['source_evidence'][1:]])
        self.assertEqual(['2411.91001','2411.91002'],row['source_ids']);self.assertEqual('gaps_found',row['state'])

    def test_current_policy_source_total_change_on_page_zero_starts_new_generation(self):
        aid,task,old=self.current_audit()
        with patch.object(arxiv_monitor,'discover',return_value=self.audit_page([],0,exhausted=True,cursor={'start':0})):
            history.audit(task)
        row=store.one('SELECT * FROM coverage_audits WHERE id=%s',(aid,))
        self.assertEqual(old,row['source_evidence'][0]);self.assertEqual(3,row['source_evidence'][1]['reference_generation'])
        self.assertEqual([],row['source_ids']);self.assertEqual(0,row['source_total']);self.assertEqual('verified',row['state'])

    def test_mid_page_count_drift_preserves_actual_page_and_restarts_at_zero(self):
        aid,task,old=self.current_audit()
        store.one("UPDATE pipeline_queue SET payload=payload||%s WHERE id=%s RETURNING id",(Jsonb({'reference_generation':3}),task['id']))
        first=self.audit_page(['2411.92001'],2,exhausted=False,cursor={'start':1})
        changed=self.audit_page(['2411.92002'],3,exhausted=False,cursor={'start':2})
        fresh=self.audit_page(['2411.93001'],1,exhausted=True,cursor={'start':1})
        with patch.object(arxiv_monitor,'discover',side_effect=[first,changed,fresh]) as discover:
            history.audit(self.task(task['id']));history.audit(self.task(task['id']))
            drift=store.one('SELECT * FROM coverage_audits WHERE id=%s',(aid,))
            self.assertEqual('reference_refresh_needed',drift['state']);self.assertIsNone(drift['source_total'])
            self.assertEqual({},drift['cursor']);self.assertEqual({},self.task(task['id'])['cursor'])
            self.assertTrue(drift['source_evidence'][-1]['source_total_changed_mid_pagination'])
            history.audit(self.task(task['id']))
        self.assertEqual({},discover.call_args_list[2].args[1])
        row=store.one('SELECT * FROM coverage_audits WHERE id=%s',(aid,))
        self.assertEqual(old,row['source_evidence'][0]);self.assertEqual([2,3,3,4],[e['reference_generation'] for e in row['source_evidence']])
        self.assertEqual(['2411.93001'],row['source_ids']);self.assertEqual('gaps_found',row['state'])

    def test_raw_page_cursor_and_normalization_enqueue_roll_back_together(self):
        _,part=self.partition();found=self.found()
        with patch.object(history,'enqueue',side_effect=RuntimeError('SYNTHETIC transaction failure')):
            with self.assertRaisesRegex(RuntimeError,'transaction failure'):
                history.commit_page(part,found,{})
        row=store.one('SELECT * FROM historical_partitions WHERE id=%s',(part['id'],))
        self.assertEqual({},row['cursor'])
        self.assertEqual(0,row['pages'])
        self.assertEqual(0,store.one('SELECT count(*) AS n FROM harvest_pages WHERE partition_id=%s',(part['id'],))['n'])
        self.assertEqual(0,store.one("SELECT count(*) AS n FROM pipeline_queue WHERE payload->>'partition_id'=%s",(part['id'],))['n'])
        page_id=history.commit_page(part,found,{})
        self.assertEqual(page_id,history.commit_page(part,found,{}))
        row=store.one('SELECT * FROM historical_partitions WHERE id=%s',(part['id'],))
        self.assertEqual(1,row['pages'])
        self.assertEqual(found['cursor'],row['cursor'])
        self.assertEqual(1,store.one("SELECT count(*) AS n FROM pipeline_queue WHERE payload->>'partition_id'=%s",(part['id'],))['n'])

    def test_exhausted_oai_token_without_source_total_never_claims_coverage(self):
        campaign,part=self.partition()
        history.commit_page(part,self.found(exhausted=True,cursor={}),{})
        coverage=historical_api._coverage(campaign)
        self.assertTrue(coverage['pagination_complete'])
        self.assertIsNone(coverage['source_total'])
        self.assertIsNone(coverage['target_expected_total'])
        self.assertFalse(coverage['complete_coverage_verifiable'])
        self.assertFalse(coverage['verified_complete'])
        self.assertIn('2024-11',coverage['missing_target_months'])

    def test_inconsistent_later_source_total_invalidates_prior_denominator(self):
        campaign,part=self.partition()
        initial=self.found(coverage={'source_total':10,'raw_record_count':1})
        history.commit_page(part,initial,{})
        current=store.one('SELECT * FROM historical_partitions WHERE id=%s',(part['id'],))
        changed=self.found(exhausted=True,cursor={},coverage={'source_total':None,
          'source_total_inconsistent':True,'raw_record_count':1})
        history.commit_page(current,changed,initial['cursor'])
        row=store.one('SELECT * FROM historical_partitions WHERE id=%s',(part['id'],))
        self.assertIsNone(row['source_total'])
        coverage=historical_api._coverage(campaign)
        self.assertIsNone(coverage['source_total'])
        self.assertFalse(coverage['complete_coverage_verifiable'])

    def test_expired_token_restarts_same_partition_and_preserves_indexed_work(self):
        _,part=self.partition();found=self.found()
        history.commit_page(part,found,{})
        task=store.one("SELECT * FROM pipeline_queue WHERE role='normalization' AND payload->>'partition_id'=%s",(part['id'],))
        normalization.process(task)
        cid=store.one('SELECT id FROM research_candidates WHERE candidate_key=%s',('arxiv:'+found['candidates'][0]['metadata']['canonical_arxiv_id'],))['id']
        resumed=store.one('SELECT p.*,c.target_start,c.target_end FROM historical_partitions p JOIN historical_campaigns c ON c.id=p.campaign_id WHERE p.id=%s',(part['id'],))
        with patch.object(oai,'fetch_page',side_effect=oai.OAIError('SYNTHETIC expired token',code='badResumptionToken')):
            history.harvest(resumed)
        restart=store.one('SELECT * FROM historical_partitions WHERE id=%s',(part['id'],))
        self.assertEqual({},restart['cursor'])
        self.assertEqual('queued',restart['state'])
        self.assertEqual(1,restart['token_restarts'])
        self.assertEqual(1,restart['pages'])
        self.assertIsNotNone(store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s',(cid,)))
        history.commit_page(part,found,{})
        self.assertEqual(1,store.one('SELECT pages FROM historical_partitions WHERE id=%s',(part['id'],))['pages'])

    def test_metadata_page_normalizes_all_123_matches_in_resume_chunks(self):
        _,part=self.partition();candidates=[paper() for _ in range(123)]
        history.commit_page(part,self.found(candidates=candidates,coverage={'raw_record_count':123,'source_total':None}),{})
        task=store.one("SELECT * FROM pipeline_queue WHERE role='normalization' AND payload->>'partition_id'=%s",(part['id'],))
        for expected,state in ((50,'queued'),(100,'queued'),(123,'completed')):
            normalization.process(task)
            task=self.task(task['id'])
            self.assertEqual(expected,task['cursor']['offset'])
            self.assertEqual(state,task['state'])
        self.assertEqual(123,store.one('SELECT count(*) AS n FROM candidate_observations WHERE job_id=%s',(part['id'],))['n'])
        self.assertEqual(123,store.one('SELECT count(*) AS n FROM paper_index_state WHERE source_page_id IN (SELECT id FROM harvest_pages WHERE partition_id=%s)',(part['id'],))['n'])

    def test_first_submission_target_not_header_update_or_latest_revision(self):
        for first,expected in (('2008-11-03','out_of_target'),('2024-11-03','in_target'),
                                ('2026-11-02','in_target'),('2026-11-03','out_of_target')):
            candidate=paper(first);item=self.saved(candidate)
            normalization.save_classification(item['candidate_id'],item['version_id'],candidate)
            row=store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s',(item['candidate_id'],))
            self.assertEqual(expected,row['target_membership'])
            self.assertEqual(date.fromisoformat(first),row['first_submitted_at'])
        self.assertNotEqual(row['first_submitted_at'],row['latest_version_at'].date()-timedelta(days=1))

    def test_daily_budget_depletion_defers_and_next_day_resets(self):
        store.one("INSERT INTO budget_windows(role,daily_limit,used) VALUES('fulltext',2,2) RETURNING role")
        allowed,delay=pipeline.reserve_budget('fulltext')
        self.assertFalse(allowed);self.assertGreater(delay,0)
        saved=self.saved(paper())
        task=self.queue('fulltext','acquire_candidate',{'candidate_id':saved['candidate_id'],'metadata_version_id':saved['version_id']})
        with patch.object(pipeline.acquisition,'acquire') as acquire:
            pipeline.process(task)
            acquire.assert_not_called()
        self.assertEqual('budget_wait',self.task(task['id'])['state'])
        store.one("UPDATE budget_windows SET window_start=CURRENT_DATE-1,next_reset_at=now()-interval '1 second' WHERE role='fulltext' RETURNING role")
        self.assertEqual((True,0),pipeline.reserve_budget('fulltext'))
        row=store.one("SELECT * FROM budget_windows WHERE role='fulltext'")
        self.assertEqual(1,row['used'])
        self.assertEqual(date.today(),row['window_start'])
        self.assertGreater(row['next_reset_at'],datetime.now(timezone.utc))

    def test_budget_does_not_reset_repeatedly_when_worker_local_day_differs(self):
        database_today=store.one('SELECT CURRENT_DATE AS today')['today']
        class DifferentLocalDate(date):
            @classmethod
            def today(cls):
                return database_today+timedelta(days=1)
        role='SYNTHETIC_timezone_budget'
        store.one('INSERT INTO budget_windows(role,daily_limit,used) VALUES(%s,1,1) RETURNING role',(role,))
        with patch.object(pipeline,'date',DifferentLocalDate):
            self.assertFalse(pipeline.reserve_budget(role)[0])
            self.assertFalse(pipeline.reserve_budget(role)[0])
        self.assertEqual(1,store.one('SELECT used FROM budget_windows WHERE role=%s',(role,))['used'])

    def test_paper_without_lawful_pdf_does_not_acquire_abstract_landing_page(self):
        candidate={'kind':'paper','url':'https://proceedings.mlr.press/v999/synthetic-abstract.html',
          'title':'SYNTHETIC TEST abstract only','metadata':{'publication_date':'2025-11-03','synthetic':True}}
        saved=self.saved(candidate)
        task=self.queue('fulltext','acquire_candidate',{'candidate_id':saved['candidate_id'],'metadata_version_id':saved['version_id']})
        before=datetime.now(timezone.utc)
        with patch.object(pipeline,'reserve_budget',return_value=(True,0)),\
             patch.object(pipeline.acquisition,'acquire') as acquire,\
             patch.object(pipeline.acquisition,'fetch') as fetch:
            pipeline.process(task)
            acquire.assert_not_called();fetch.assert_not_called()
        row=self.task(task['id'])
        self.assertEqual('retry_wait',row['state'])
        self.assertEqual('fulltext_url_unavailable',row['error']['code'])
        self.assertGreaterEqual((row['next_run_at']-before).total_seconds(),86399)
        self.assertIsNone(store.one('SELECT artifact_id FROM research_candidates WHERE id=%s',(saved['candidate_id'],))['artifact_id'])

    def test_proceedings_page_ledger_checkpoint_and_handoff_are_atomic_and_replay_safe(self):
        from rt_agent import proceedings
        task=self.queue('historical','proceedings_page',{'scope':{'provider':'pmlr','volume':9999,'synthetic':True}})
        found={'candidates':[paper(),paper()],'cursor':{'volume_offset':1},'exhausted':False,
          'coverage':{'raw_path':'SYNTHETIC_TEST/proceedings.yaml','source_total':None},
          'unmatched':[],'unparsed_records':[]}
        with patch.object(proceedings,'discover',return_value=found),\
             patch.object(history,'enqueue',side_effect=RuntimeError('SYNTHETIC handoff interruption')):
            pipeline.process(task)
        self.assertEqual({},self.task(task['id'])['cursor'])
        self.assertEqual(0,store.one('SELECT count(*) AS n FROM proceedings_pages WHERE harvest_id=%s',(task['id'],))['n'])
        self.assertIsNone(store.one('SELECT * FROM proceedings_harvests WHERE id=%s',(task['id'],)))
        with patch.object(proceedings,'discover',return_value=found):
            pipeline.process(task)
            # Replay the same pre-commit task snapshot after a host interruption.
            pipeline.process(task)
        self.assertEqual(found['cursor'],self.task(task['id'])['cursor'])
        harvest=store.one('SELECT * FROM proceedings_harvests WHERE id=%s',(task['id'],))
        self.assertEqual(1,harvest['pages'])
        self.assertEqual(2,harvest['records_seen'])
        self.assertEqual(1,store.one('SELECT count(*) AS n FROM proceedings_pages WHERE harvest_id=%s',(task['id'],))['n'])
        self.assertEqual(1,store.one("SELECT count(*) AS n FROM pipeline_queue WHERE role='normalization' AND payload->>'job_id'=%s",(task['id'],))['n'])

    def test_proceedings_l2_fetches_pdf_not_abstract_landing_page(self):
        candidate={'kind':'paper','url':'https://proceedings.mlr.press/v999/synthetic.html',
          'title':'SYNTHETIC TEST official proceedings',
          'metadata':{'publication_date':'2025-11-03','publication_date_precision':'day',
            'pdf_url':'https://proceedings.mlr.press/v999/synthetic/synthetic.pdf','synthetic':True}}
        saved=self.saved(candidate)
        task=self.queue('fulltext','acquire_candidate',{'candidate_id':saved['candidate_id'],'metadata_version_id':saved['version_id']})
        response={'body':b'%PDF SYNTHETIC','url':candidate['metadata']['pdf_url'],'raw_sha256':uuid.uuid4().hex,
          'raw_path':'SYNTHETIC_TEST/paper.pdf','fetched_at':'2026-01-01T00:00:00Z'}
        parsed={'sections':[{'heading':'Method','text':'SYNTHETIC TEST full paper method.','locator':{'page':1}}],
          'links':[],'coverage':{'pages':1,'empty_or_unreadable_pages':[]}}
        with patch.object(pipeline.acquisition,'fetch',return_value=response) as fetch,\
             patch.object(pipeline.acquisition,'parse_pdf',return_value=parsed),\
             patch.object(pipeline.acquisition,'acquire') as acquire:
            pipeline.fulltext(task)
            fetch.assert_called_once_with(candidate['metadata']['pdf_url'],24_000_000)
            acquire.assert_not_called()
        result=store.one('SELECT * FROM research_candidates WHERE id=%s',(saved['candidate_id'],))
        artifact=store.artifact(result['artifact_id'])
        self.assertEqual('paper',artifact['kind'])
        self.assertEqual('fulltext_acquired',artifact['content_status'])
        self.assertNotEqual('complete',artifact['analysis_status'])

    def test_cached_document_replay_keeps_real_source_acquisition_date(self):
        candidate=paper();saved=self.saved(candidate)
        doc=synthetic_document(key='arxiv:'+candidate['metadata']['canonical_arxiv_id'])
        doc.update(content_status='fulltext_acquired',source_url=candidate['url'],metadata=candidate['metadata'],
                   fetched_at='2025-12-01T01:02:03Z',raw_path='SYNTHETIC_TEST/cached.pdf')
        task=self.queue('fulltext','acquire_candidate',{'candidate_id':saved['candidate_id'],'metadata_version_id':saved['version_id']},
                        {'document':doc})
        with patch.object(pipeline.acquisition,'acquire') as acquire,patch.object(pipeline.acquisition,'fetch') as fetch:
            pipeline.fulltext(task)
            acquire.assert_not_called();fetch.assert_not_called()
        result=store.one('SELECT artifact_id FROM research_candidates WHERE id=%s',(saved['candidate_id'],))
        artifact=store.artifact(result['artifact_id'])
        self.assertEqual(datetime(2025,12,1,1,2,3,tzinfo=timezone.utc),artifact['latest_successful_check_at'])
        self.assertEqual('2025-12-01T01:02:03Z',artifact['data_as_of'])

    def test_role_claims_keep_monitors_and_pipeline_references_separate(self):
        monitor=ms.register('SYNTHETIC TEST monitor','arxiv_api',{'query':'SYNTHETIC TEST'},86400)
        store.one('UPDATE monitor_subscriptions SET next_due_at=now()+interval \'1 day\' WHERE id=%s RETURNING id',(monitor['id'],))
        increment=store.create_job('continuous',{'provider':'arxiv_api','monitor_id':monitor['id']},{'max_items':100})
        deep=store.create_job('backfill',{'provider':'arxiv','url':'https://arxiv.org/abs/2511.12345'},{'max_items':3})
        repo=store.create_job('continuous',{'provider':'github_repository','url':'https://github.com/SyntheticFixture/example'},{'max_items':3})
        reference=store.create_job('backfill',{'provider':'arxiv_oai'},{'max_items':3})
        store.one("UPDATE research_jobs SET status='pipeline_managed',processing_role='pipeline_reference' WHERE id=%s RETURNING id",(reference['id'],))
        with patch.object(ms,'schedule_due'):
            self.assertEqual(deep['id'],worker.claim('fulltext')['id'])
            self.assertEqual(repo['id'],worker.claim('github')['id'])
            self.assertEqual(increment['id'],worker.claim('incremental')['id'])
        self.assertEqual('pipeline_managed',store.job(reference['id'])['status'])

    def test_sparse_reclassification_preserves_known_submission_and_index_date(self):
        candidate=paper();saved=self.saved(candidate)
        normalization.save_classification(saved['candidate_id'],saved['version_id'],candidate)
        sparse=copy.deepcopy(candidate)
        sparse['metadata'].pop('first_submitted_at')
        normalization.save_classification(saved['candidate_id'],saved['version_id'],sparse)
        row=store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s',(saved['candidate_id'],))
        self.assertEqual(date(2025,11,3),row['first_submitted_at'])
        self.assertEqual(date(2025,11,3),row['index_date'])
        self.assertEqual('arxiv_first_submission',row['date_basis'])
        self.assertEqual('in_target',row['target_membership'])

    def test_precise_publication_added_later_can_resolve_unknown_date(self):
        candidate={'kind':'paper','url':'https://proceedings.mlr.press/v999/synthetic-date.html',
          'title':'SYNTHETIC TEST official publication','metadata':{'categories':['cs.AI'],'synthetic':True}}
        saved=self.saved(candidate)
        normalization.save_classification(saved['candidate_id'],saved['version_id'],candidate)
        candidate['metadata'].update(publication_date='2025-11-03',publication_date_precision='day')
        normalization.save_classification(saved['candidate_id'],saved['version_id'],candidate)
        row=store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s',(saved['candidate_id'],))
        self.assertEqual(date(2025,11,3),row['index_date'])
        self.assertEqual('in_target',row['target_membership'])

    def test_arxiv_unknown_submission_is_not_replaced_by_later_publication(self):
        candidate=paper(publication_date='2025-11-03',publication_date_precision='day')
        candidate['metadata'].pop('first_submitted_at')
        saved=self.saved(candidate)
        normalization.save_classification(saved['candidate_id'],saved['version_id'],candidate)
        row=store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s',(saved['candidate_id'],))
        self.assertIsNone(row['first_submitted_at'])
        self.assertIsNone(row['index_date'])
        self.assertEqual('unknown_date',row['target_membership'])

    def test_proceedings_later_clean_page_does_not_erase_earlier_parse_gap(self):
        from rt_agent import proceedings
        task=self.queue('historical','proceedings_page',{'scope':{'provider':'pmlr','volume':9999,'synthetic':True}})
        first={'candidates':[paper()],'cursor':{'volume_offset':1},'exhausted':False,
          'coverage':{'raw_path':'SYNTHETIC_TEST/bad-volume.yaml'},'unmatched':[],
          'unparsed_records':[{'raw':'SYNTHETIC malformed record','error':'Missing identifier'}]}
        last={'candidates':[paper()],'cursor':{},'exhausted':True,
          'coverage':{'raw_path':'SYNTHETIC_TEST/clean-volume.yaml'},'unmatched':[],'unparsed_records':[]}
        with patch.object(proceedings,'discover',side_effect=[first,last]):
            pipeline.process(task)
            pipeline.process(self.task(task['id']))
        harvest=store.one('SELECT * FROM proceedings_harvests WHERE id=%s',(task['id'],))
        self.assertEqual(2,harvest['pages'])
        self.assertEqual('completed_with_gaps',harvest['state'])
        self.assertEqual(1,store.one('SELECT sum(unparsed) AS n FROM proceedings_pages WHERE harvest_id=%s',(task['id'],))['n'])
