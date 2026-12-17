"""Count semantics on retained synthetic fixtures, never source coverage proof."""
import sys,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from rt_agent import historical_api as api,history,store
from tests.test_store import IsolatedPostgresTest


class HistoricalCountProjectionTests(IsolatedPostgresTest):
    def candidate(self,first='2025-01-10',categories=None,normalized=None,artifact=None,status='metadata_only',kind='paper'):
        qid=store.identifier();key='SYNTHETIC:'+qid
        row=store.one('''INSERT INTO research_candidates(id,candidate_key,kind,canonical_url,title,metadata,artifact_id,status)
          VALUES(%s,%s,%s,%s,'SYNTHETIC count semantics fixture',%s,%s,%s) RETURNING *''',
          (qid,key,kind,'https://example.org/SYNTHETIC/'+qid,Jsonb({'synthetic':True,'first_submitted_at':first,
            'categories':['cs.AI'] if categories is None else categories,'extra_metadata':'SYNTHETIC '*3000}),artifact,status))
        if normalized is not None:
            values={'first':'2025-01-10','index':'2025-01-10','membership':'in_target','relevance':'core_in_scope',
              'status':'verified_v1_history','lower':None,'upper':None};values.update(normalized)
            store.one('''INSERT INTO paper_index_state(candidate_id,first_submitted_at,index_date,target_membership,relevance,
              normalization_status,policy_version,submission_date_status,date_lower_bound,date_upper_bound)
              VALUES(%s,%s,%s,%s,%s,'normalized','SYNTHETIC',%s,%s,%s) RETURNING candidate_id''',
              (qid,values['first'],values['index'],values['membership'],values['relevance'],values['status'],values['lower'],values['upper']))
        return row

    def artifact(self,content='fulltext_acquired',kind='paper',analysis='complete',deep=True,truncated=False,raw=False):
        aid=store.identifier();vid=store.identifier()
        document={'content_status':content,'coverage':{'truncated':truncated},
          'sections':[{'text':'SYNTHETIC original fulltext payload '*10000}]}
        if raw:document['raw_path']='SYNTHETIC/retained-original.pdf'
        extracted={'analysis_status':analysis,'coverage':{'deep_analysis_complete':deep},
          'large_unrelated_analysis_field':'SYNTHETIC '*3000}
        with store.connection() as conn:
            conn.execute('''INSERT INTO research_artifacts(id,artifact_key,kind,title,source_url,metadata)
              VALUES(%s,%s,%s,'SYNTHETIC artifact','https://example.org/SYNTHETIC','{"synthetic":true}')''',(aid,aid,kind))
            conn.execute('''INSERT INTO artifact_versions(id,artifact_id,version,raw_sha256,document,extraction,extractor_version)
              VALUES(%s,%s,'v1',%s,%s,%s,'SYNTHETIC')''',(vid,aid,'0'*64,Jsonb(document),Jsonb(extracted)))
            conn.execute('UPDATE research_artifacts SET current_version=%s WHERE id=%s',(vid,aid))
        return aid

    def delta(self,before,expected):
        after=api.database_summary()
        for key,value in expected.items():self.assertEqual(value,after[key]-before[key],key)
        self.assertFalse(after['historical']['verified_complete'])
        self.assertIsNone(after['historical']['target_expected_total'])
        return after

    def link(self,candidate,status):
        store.one('''INSERT INTO paper_code_links(id,paper_key,repository_key,status,signals,evidence)
          VALUES(%s,%s,%s,%s,'[]','{"synthetic":true}') RETURNING id''',
          (store.identifier(),candidate['candidate_key'],'SYNTHETIC:repo:'+store.identifier(),status))

    def test_boundary_dates_legacy_fallback_and_existing_normalized_unknown_date(self):
        before=api.database_summary()
        self.candidate('2024-11-03T12:00:00Z')
        self.candidate('2026-11-02',['cs.DC'])
        self.candidate('2026-02-30',normalized={'index':'2025-01-11','relevance':'matched_ai'})
        self.candidate('2025-01-10',normalized={'first':None,'index':None,'membership':'unknown_date'})
        self.candidate('2026-02-30')
        self.candidate('2019-01-01')
        self.delta(before,{'all_indexed_papers':6,'metadata_target_total':3,'target_verified_dates':1,
          'target_dates_pending_verification':2,'indexed_papers':2,'pending_relevance':1,'pending_normalization':4,
          'unknown_first_submission':2,'outside_target_window':1,'pending_papers':3})

    def test_coarse_publication_bounds_must_fit_entirely_and_membership_remains_authoritative(self):
        before=api.database_summary()
        self.candidate(normalized={'first':'2024-11-15','index':'2024-11-15','lower':'2024-11-01','upper':'2024-11-30'})
        self.candidate(normalized={'first':'2024-12-01','index':'2024-12-01','lower':'2024-12-01','upper':'2024-12-31',
          'status':'verified_official_publication_interval','relevance':'matched_ai'})
        self.candidate(normalized={'first':'2026-11-02','index':'2026-11-02','lower':'2026-11-01','upper':'2026-11-30'})
        self.candidate(normalized={'membership':'out_of_target'})
        self.candidate(normalized={'first':None,'index':None,'lower':'2025-01-01','upper':'2025-01-31',
          'status':'verified_official_publication_interval'})
        self.delta(before,{'all_indexed_papers':5,'metadata_target_total':2,'target_verified_dates':2,
          'outside_target_window':3,'unknown_first_submission':0,'indexed_papers':2,'pending_normalization':0})

    def test_resolved_aliases_are_excluded_but_review_aliases_and_paper_only_scope_remain(self):
        before=api.database_summary();canonical=self.candidate();work=self.candidate();legacy=self.candidate();review=self.candidate()
        self.candidate(kind='repository')
        for alias,status in ((work,'resolved'),(review,'needs_review')):
            store.one('''INSERT INTO paper_work_aliases(id,alias_candidate_id,canonical_candidate_id,status,rule_version,evidence)
              VALUES(%s,%s,%s,%s,'SYNTHETIC','{"synthetic":true}') RETURNING id''',
              (store.identifier(),alias['id'],canonical['id'],status))
        store.one('''INSERT INTO candidate_aliases(id,alias_candidate_id,canonical_candidate_id,repository_id,canonical_url,evidence)
          VALUES(%s,%s,%s,'SYNTHETIC-repo','https://example.org/SYNTHETIC','{"synthetic":true}') RETURNING id''',
          (store.identifier(),legacy['id'],canonical['id']))
        after=self.delta(before,{'all_indexed_papers':2,'metadata_target_total':2,'indexed_papers':2})
        self.assertEqual(1,after['paper_identity_resolution']['resolved_aliases']-before['paper_identity_resolution']['resolved_aliases'])
        self.assertEqual(1,after['paper_identity_resolution']['review_aliases']-before['paper_identity_resolution']['review_aliases'])

    def test_fulltext_deep_parse_truncation_repository_and_all_time_counts_stay_distinct(self):
        before=api.database_summary()
        variants=[{}, {'content':'full_text','deep':False},{'content':'fulltext','truncated':True},
          {'content':'parse_incomplete','raw':True},{'content':'parse_incomplete','raw':False},
          {'kind':'repository'},{'analysis':'extractive_only'}]
        for variant in variants:self.candidate(artifact=self.artifact(**variant))
        self.candidate('2019-01-01',artifact=self.artifact(analysis='deep_analysis_complete'))
        self.delta(before,{'all_indexed_papers':8,'metadata_target_total':7,'fulltext_papers':5,'fulltext_papers_all_time':6,
          'technical_analysis_complete':1,'technical_analysis_complete_all_time':2,'fulltext_parse_incomplete':2,
          'restricted_failed':2,'pending_papers':6,'outside_target_window':1})

    def test_failure_sources_and_multiple_code_links_count_each_candidate_once(self):
        before=api.database_summary()
        restricted=self.candidate(status='restricted');queue_failure=self.candidate();job_failure=self.candidate()
        completed=self.candidate();paused=self.candidate();unavailable=self.candidate(artifact=self.artifact(content='unavailable'))
        outside=self.candidate('2019-01-01',status='failed')
        with store.connection() as conn:
            for candidate,state in ((queue_failure,'retry_wait'),(completed,'completed')):
                task=history.enqueue(conn,'fulltext','candidate','SYNTHETIC:'+candidate['id'],{'candidate_id':candidate['id']})
                conn.execute('UPDATE pipeline_queue SET state=%s WHERE id=%s',(state,task))
        for candidate,status in ((job_failure,'failed'),(paused,'paused')):
            job=store.create_job('backfill',{'candidate_id':candidate['id'],'synthetic':True},{'synthetic':True})
            store.one('UPDATE research_jobs SET status=%s WHERE id=%s RETURNING id',(status,job['id']))
        self.link(restricted,'official_implementation');self.link(restricted,'official_implementation')
        self.link(queue_failure,'third_party_reproduction');self.link(job_failure,'unverified')
        self.link(completed,'official_implementation');self.link(outside,'official_implementation')
        self.delta(before,{'all_indexed_papers':7,'metadata_target_total':6,'restricted_failed':4,
          'code_linked_papers':3,'code_linked_papers_all_time':4,'outside_target_window':1})


if __name__=='__main__':
    import unittest
    unittest.main()
