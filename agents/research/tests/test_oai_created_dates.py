"""Real PostgreSQL regressions for structured-created claims, never source coverage."""
import copy
import uuid
from datetime import date

from tests.test_store import IsolatedPostgresTest
from psycopg.types.json import Jsonb
from rt_agent import history,monitor_store as ms,normalization,store


class StructuredCreatedDateTests(IsolatedPostgresTest):
    def candidate(self,**overrides):
        identifier='9999.'+str(int(uuid.uuid4().hex[:10],16)%100000).zfill(5)
        metadata={'arxiv_id':identifier,'canonical_arxiv_id':identifier,
                  'metadata_source':'arxiv_official_oai_pmh','oai_metadata_prefix':'arXiv',
                  'source_created_at':'2026-10-15','first_submitted_at':'2026-10-15',
                  'version_at':'2026-10-16T12:00:00Z','version_history':[],
                  'source_url':'https://oaipmh.arxiv.org/oai?SYNTHETIC-created',
                  'raw_sha256':'c'*64,'categories':['cs.AI'],
                  'abstract':'SYNTHETIC TEST autonomous agent system.',
                  'synthetic':True}
        metadata.update(overrides)
        return {'url':'https://arxiv.org/abs/'+identifier,'kind':'paper',
                'title':'SYNTHETIC TEST agent system with a source created claim','metadata':metadata}

    def save(self,candidate):
        job=self.new_job()
        saved=ms.save_page(job,{'candidates':[candidate],'coverage':{'synthetic':True}})[0]
        return job,saved

    def seed_date(self,candidate_id,status='unverified_source_claim',first=date(2026,10,15),evidence=None):
        return store.one('''INSERT INTO paper_index_state(candidate_id,first_submitted_at,index_date,
          date_lower_bound,date_upper_bound,date_precision,date_basis,target_membership,
          normalization_status,relevance,policy_version,submission_date_status,submission_date_evidence)
          VALUES(%s,%s,%s,%s,%s,'day','arxiv_first_submission','in_target','normalized','core_in_scope','SYNTHETIC prior policy',%s,%s)
          RETURNING *''',(candidate_id,first,first,first,first,status,Jsonb(evidence or {'source_url':'SYNTHETIC prior date source'})))

    def assert_unknown(self,candidate_id):
        indexed=store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s',(candidate_id,))
        for field in ('first_submitted_at','index_date','date_lower_bound','date_upper_bound','date_precision'):
            self.assertIsNone(indexed[field],field)
        self.assertEqual('unknown_date',indexed['target_membership'])
        self.assertEqual('unverified_source_created_date',indexed['submission_date_status'])
        return indexed

    def test_new_created_only_record_has_no_derived_target_date_and_keeps_original_metadata(self):
        candidate=self.candidate();original=copy.deepcopy(candidate['metadata']);_,saved=self.save(candidate)
        normalization.save_classification(saved['candidate_id'],saved['version_id'],candidate)
        self.assert_unknown(saved['candidate_id'])
        persisted=store.one('SELECT metadata FROM research_candidates WHERE id=%s',(saved['candidate_id'],))
        self.assertEqual(original,persisted['metadata'])
        self.assertEqual(0,store.one("SELECT count(*) n FROM pipeline_queue WHERE kind='acquire_candidate' AND payload->>'candidate_id'=%s",(saved['candidate_id'],))['n'])

    def test_legacy_weak_date_cannot_reappear_through_upsert_or_sparse_fallback(self):
        candidate=self.candidate(publication_date='2026-10-15',date_precision='day');_,saved=self.save(candidate)
        prior=self.seed_date(saved['candidate_id'])
        normalization.save_classification(saved['candidate_id'],saved['version_id'],candidate)
        indexed=self.assert_unknown(saved['candidate_id'])
        self.assertEqual(str(prior['first_submitted_at']),indexed['submission_date_evidence']['superseded_weak_date']['first_submitted_at'])
        sparse=copy.deepcopy(candidate)
        for key in ('first_submitted_at','source_created_at'):sparse['metadata'].pop(key)
        normalization.save_classification(saved['candidate_id'],saved['version_id'],sparse)
        self.assert_unknown(saved['candidate_id'])

    def test_all_strong_dates_and_conflicts_survive_old_created_only_metadata(self):
        for status in ('verified_v1_history','verified_submission_history','verified_snapshot_v1_history','date_conflict_needs_review'):
            with self.subTest(status=status):
                candidate=self.candidate();_,saved=self.save(candidate)
                proof={'source_url':'SYNTHETIC strong '+status,'basis':'SYNTHETIC explicit v1 history'}
                prior=self.seed_date(saved['candidate_id'],status,date(2025,1,4),proof)
                normalization.save_classification(saved['candidate_id'],saved['version_id'],candidate)
                indexed=store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s',(saved['candidate_id'],))
                for field in ('first_submitted_at','index_date','date_lower_bound','date_upper_bound','target_membership','submission_date_status','submission_date_evidence'):
                    self.assertEqual(prior[field],indexed[field],field)

    def test_explicit_api_published_and_raw_v1_dates_keep_their_distinct_semantics(self):
        api=self.candidate(metadata_source='arxiv_official_api',oai_metadata_prefix=None,
                           discovery='arxiv_official_api',raw_entry={'published':'2025-01-04T12:00:00Z'},
                           first_submitted_at='2025-01-04T12:00:00Z')
        _,saved=self.save(api);normalization.save_classification(saved['candidate_id'],saved['version_id'],api)
        indexed=store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s',(saved['candidate_id'],))
        self.assertEqual(date(2025,1,4),indexed['index_date'])
        self.assertEqual('unverified_source_claim',indexed['submission_date_status'])
        raw=self.candidate(oai_metadata_prefix='arXivRaw',version_history=[{'version':'v1','date':'2025-02-03T12:00:00Z'}])
        _,saved=self.save(raw);normalization.save_classification(saved['candidate_id'],saved['version_id'],raw)
        indexed=store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s',(saved['candidate_id'],))
        self.assertEqual(date(2025,2,3),indexed['index_date'])
        self.assertEqual('verified_v1_history',indexed['submission_date_status'])

    def test_normal_metadata_queue_replay_does_not_restore_weak_date_or_duplicate_versions(self):
        candidate=self.candidate();job,saved=self.save(candidate);self.seed_date(saved['candidate_id'])
        with store.connection() as conn:
            task_id=history.enqueue(conn,'normalization','metadata_page','SYNTHETIC-created-reclass:'+uuid.uuid4().hex,
                                    {'job_id':job['id'],'candidates':[candidate],'priority':'bulk_bootstrap'})
        task=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task_id,));normalization.process(task)
        self.assert_unknown(saved['candidate_id'])
        normalization.process(dict(task,cursor={}))
        self.assert_unknown(saved['candidate_id'])
        self.assertEqual(1,store.one('SELECT count(*) n FROM candidate_versions WHERE candidate_id=%s',(saved['candidate_id'],))['n'])
