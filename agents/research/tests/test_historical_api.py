"""Read-only history API business cases with retained synthetic PostgreSQL data."""
import sys
import uuid
from datetime import date,datetime,timedelta,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from test_store import IsolatedPostgresTest,synthetic_document,synthetic_extraction
from rt_agent import historical_api as api,store


class HistoricalApiTests(IsolatedPostgresTest):
    def candidate(self,first=None,categories=None,normalized=None,artifact=None):
        identifier=store.identifier()
        key='arxiv:SYNTHETIC-'+uuid.uuid4().hex
        metadata={'synthetic':True,'categories':categories or [],'first_submitted_at':first}
        row=store.one('''INSERT INTO research_candidates(id,candidate_key,kind,canonical_url,title,metadata,artifact_id)
                        VALUES(%s,%s,'paper',%s,%s,%s,%s) RETURNING *''',
            (identifier,key,'https://example.org/SYNTHETIC/'+identifier,'SYNTHETIC TEST — history API',Jsonb(metadata),artifact))
        if normalized:
            store.one('''INSERT INTO paper_index_state(candidate_id,first_submitted_at,target_membership,relevance,normalization_status,policy_version)
                         VALUES(%s,%s,%s,%s,'normalized','SYNTHETIC-policy') RETURNING candidate_id''',
                     (identifier,normalized['date'],normalized['membership'],normalized['relevance']))
        return row

    def campaign(self):
        identifier=store.identifier()
        return store.one('''INSERT INTO historical_campaigns(id,identity_key,target_start,target_end,harvest_cutoff,
                            earliest_datestamp,config,discovery) VALUES(%s,%s,'2024-11-03','2026-11-02','2026-11-03',
                            '2005-09-16',%s,%s) RETURNING *''',
                         (identifier,identifier,Jsonb({'synthetic':True}),Jsonb({'synthetic':True})))

    def partition(self,campaign,state='queued',source_total=None,complete=False,failures=0,category='cs.AI'):
        identifier=store.identifier()
        return store.one('''INSERT INTO historical_partitions(id,campaign_id,identity_key,category,scope_type,set_spec,
               metadata_prefix,start_datestamp,end_datestamp,state,pagination_complete,source_total,parse_failures,cursor)
               VALUES(%s,%s,%s,%s,'core','SYNTHETIC:set','arXiv','2026-01-01','2026-01-31',%s,%s,%s,%s,%s) RETURNING *''',
               (identifier,campaign['id'],identifier,category,state,complete,source_total,failures,Jsonb({'resumption_token':'SYNTHETIC-OPAQUE'})))

    def test_scope_separates_target_ai_undetermined_legacy_unknown_and_outside(self):
        before=api.database_summary()
        self.candidate('2025-01-01T10:00:00Z',['cs.RO'])
        self.candidate('2025-02-01',['cs.DC'],{'date':date(2025,2,1),'membership':'in_target','relevance':'matched_ai'})
        self.candidate('2025-03-01',['cs.DC'],{'date':date(2025,3,1),'membership':'in_target','relevance':'undetermined'})
        self.candidate('2026-02-30',['cs.AI'])
        self.candidate('2017-01-01',['cs.AI'])
        after=api.database_summary()
        self.assertEqual(5,after['all_indexed_papers']-before['all_indexed_papers'])
        self.assertEqual(3,after['metadata_target_total']-before['metadata_target_total'])
        self.assertEqual(2,after['indexed_papers']-before['indexed_papers'])
        self.assertEqual(1,after['pending_relevance']-before['pending_relevance'])
        self.assertEqual(1,after['unknown_first_submission']-before['unknown_first_submission'])
        self.assertEqual(1,after['outside_target_window']-before['outside_target_window'])

    def test_repository_acquisition_and_extractive_text_never_count_as_completed_paper_analysis(self):
        before=api.database_summary()
        job=self.new_job()
        document=synthetic_document()
        document['content_status']='fulltext_acquired'
        extraction=synthetic_extraction(document)
        extraction['coverage']={'deep_analysis_complete':True}
        paper=store.ingest(document,extraction,job['id'])
        self.candidate('2025-01-01',['cs.AI'],artifact=paper['artifact_id'])
        repository=synthetic_document()
        repository['kind']='repository'
        repository['content_status']='fulltext_acquired'
        artifact=store.ingest(repository,synthetic_extraction(repository),job['id'])
        self.candidate('2025-01-02',['cs.AI'],artifact=artifact['artifact_id'])
        after=api.database_summary()
        self.assertEqual(1,after['fulltext_papers']-before['fulltext_papers'])
        self.assertEqual(0,after['technical_analysis_complete']-before['technical_analysis_complete'])

    def test_finished_token_chain_without_source_total_does_not_verify_history(self):
        campaign=self.campaign()
        self.partition(campaign,'completed',complete=True)
        report=api.coverage(campaign['id'])
        self.assertTrue(report['pagination_complete'])
        self.assertFalse(report['verified_complete'])
        self.assertIsNone(report['source_total'])
        self.assertIsNone(report['target_expected_total'])
        self.assertFalse(report['complete_coverage_verifiable'])
        self.assertEqual(25,len(report['missing_target_months']))
        self.assertIn('not zero-paper',report['missing_target_months_basis'])

    def test_partitions_keep_retry_budget_cursor_and_pages_are_only_api_pagination(self):
        campaign=self.campaign()
        one=self.partition(campaign,'budget_wait')
        self.partition(campaign,'completed',complete=True,category='cs.RO')
        page=api.partitions(campaign_id=campaign['id'],state='budget_wait',category='cs.AI',limit=1)
        self.assertEqual(1,page['total'])
        self.assertEqual(one['id'],page['items'][0]['id'])
        self.assertEqual('SYNTHETIC-OPAQUE',page['items'][0]['cursor']['resumption_token'])
        coverage=api.coverage(campaign['id'])
        self.assertFalse(coverage['pagination_complete'])
        self.assertEqual(1,coverage['completed_partitions'])
        self.assertEqual(1,coverage['remaining_datestamp_ranges'][0]['partition_count'])

    def test_single_late_audit_cannot_verify_all_categories_or_time_strata(self):
        campaign=self.campaign()
        self.partition(campaign,'completed',source_total=1,complete=True)
        self.partition(campaign,'completed',source_total=1,complete=True,category='cs.RO')
        store.one('''INSERT INTO coverage_audits(id,campaign_id,category,sample_start,sample_end,state,source_total,
                     source_ids,missing_ids,checked_at) VALUES(%s,%s,'cs.AI','2026-11-01','2026-11-02','verified',1,%s,'[]',now()) RETURNING id''',
                  (store.identifier(),campaign['id'],Jsonb(['SYNTHETIC:1'])))
        report=api.coverage(campaign['id'])
        self.assertFalse(report['verified_complete'])
        self.assertFalse(report['audits']['passed_all_category_strata'])

    def test_pipeline_requires_recent_heartbeats_and_keeps_all_six_roles_visible(self):
        store.one("INSERT INTO service_runtime(id,pid,heartbeat,details) VALUES('historical',123,now(),%s) ON CONFLICT(id) DO UPDATE SET heartbeat=now() RETURNING id",
                  (Jsonb({'synthetic':True}),))
        store.one("INSERT INTO service_runtime(id,pid,heartbeat,details) VALUES('normalization',124,now()-interval '1 day',%s) ON CONFLICT(id) DO UPDATE SET heartbeat=now()-interval '1 day' RETURNING id",
                  (Jsonb({'synthetic':True}),))
        response=api.pipeline_status()
        roles={row['role']:row for row in response['roles']}
        self.assertEqual(6,len(roles))
        self.assertEqual('recent_heartbeat',roles['historical']['runtime_state'])
        self.assertEqual('stale_heartbeat',roles['normalization']['runtime_state'])
        self.assertEqual('not_started',roles['fulltext']['runtime_state'])
        self.assertTrue(roles['historical']['heartbeat_is_not_data_production'])
