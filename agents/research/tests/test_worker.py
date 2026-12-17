"""Durable worker business cases; network inputs are explicitly synthetic.

Every pipeline write uses a real PostgreSQL synthetic schema. These tests do not
claim real-source acceptance; production data and provider endpoints are untouched.
"""
import threading
from unittest.mock import patch

from test_store import IsolatedPostgresTest, synthetic_document, synthetic_extraction
from rt_agent import store, worker
from rt_agent.acquisition import AcquisitionError


def candidate(index):
    return {'kind': 'paper', 'url': f'https://example.org/synthetic-test/{index}',
            'title': f'SYNTHETIC TEST candidate {index}', 'metadata': {'synthetic': True}}


def acquire_synthetic(item):
    return synthetic_document('synthetic:worker:' + item['url'])


class WorkerCheckpointTests(IsolatedPostgresTest):
    def test_entry_scan_records_source_check_without_creating_research_artifact(self):
        store.import_sources()
        source = next(source for source in store.sources() if source['owner_agent'] == 'research-technology')
        job = store.create_job('on_demand', {'provider': 'official', 'url': source['original_url'],
                                           'source_id': source['source_id'], 'entry_only': True},
                               {'max_items': 1, 'max_seconds': 30})
        before = store.one('SELECT count(*) AS n FROM research_artifacts')['n']
        item = candidate('entry')
        document = acquire_synthetic(item)
        document.update({'kind': 'official_page', 'source_url': source['original_url'],
                         'content_status': 'document_acquired', 'links': []})
        found = {'candidates': [item], 'cursor': {'direct_done': True}, 'exhausted': True,
                 'coverage': {'synthetic': True, 'entry_only': True}}
        with patch('rt_agent.acquisition.discover', return_value=found), \
             patch('rt_agent.acquisition.acquire', return_value=document), \
             patch('rt_agent.extraction.extract', side_effect=AssertionError('navigation entry is not research')):
            worker.run_job(job)
        checked = store.job(job['id'])
        self.assertEqual('completed', checked['status'])
        self.assertEqual('done', checked['stage'])
        self.assertEqual(before, store.one('SELECT count(*) AS n FROM research_artifacts')['n'])
        checks = store.rows('SELECT * FROM source_checks WHERE job_id=%s', (job['id'],))
        self.assertEqual(1, len(checks))
        self.assertTrue(checks[0]['details']['entry_only'])
        self.assertTrue(checked['checkpoint']['entry_checked'])
        self.assertNotIn('last_result', checked['checkpoint'])

    def test_metadata_only_research_finishes_with_gap_and_no_fulltext_evidence(self):
        job = self.new_job()
        item = candidate('metadata-only')
        document = acquire_synthetic(item)
        document.update({'content_status': 'metadata_only', 'sections': [],
                         'gaps': ['SYNTHETIC TEST: both fulltext formats unavailable']})
        found = {'candidates': [item], 'cursor': {'start': 1}, 'exhausted': True,
                 'coverage': {'synthetic': True, 'total': 1}}
        with patch('rt_agent.acquisition.discover', return_value=found), \
             patch('rt_agent.acquisition.acquire', return_value=document):
            worker.run_job(job)
        completed = store.job(job['id'])
        self.assertEqual('completed_with_gaps', completed['status'])
        self.assertEqual('done', completed['stage'])
        self.assertEqual('metadata_only', completed['checkpoint']['failures'][0]['code'])
        result = completed['checkpoint']['last_result']
        detail = store.artifact(result['artifact_id'])
        self.assertEqual('metadata_only', detail['content_status'])
        self.assertEqual('not_analyzed', detail['analysis_status'])
        self.assertEqual([], detail['findings'])
        self.assertEqual([], detail['experiments'])

    def test_paper_follows_at_most_two_repository_clues_with_identity_pending(self):
        job = self.new_job()
        document = synthetic_document()
        document['links'] = [{'url': f'https://github.com/synthetic-test/repository-{index}',
                              'text': 'SYNTHETIC TEST code clue'} for index in range(4)]
        found = {'candidates': [candidate('linked-paper')], 'cursor': {'start': 1}, 'exhausted': True,
                 'coverage': {'synthetic': True, 'total': 1}}
        with patch('rt_agent.acquisition.discover', return_value=found), \
             patch('rt_agent.acquisition.acquire', return_value=document), \
             patch('rt_agent.extraction.extract', side_effect=synthetic_extraction):
            worker.run_job(job)
        paused = store.job(job['id'])
        self.assertEqual('paused', paused['status'])
        self.assertEqual(2, len(paused['checkpoint']['pending']))
        self.assertEqual(2, len(paused['checkpoint']['linked_repositories']))
        for linked in paused['checkpoint']['pending']:
            self.assertEqual('repository', linked['kind'])
            self.assertEqual('pending_review', linked['metadata']['official_status'])

    def test_first_batch_budget_pauses_without_claiming_whole_search_complete(self):
        job = store.create_job('backfill', {'provider': 'arxiv', 'query': 'SYNTHETIC TEST'},
                               {'max_items': 1, 'max_seconds': 30})
        found = {'candidates': [candidate(1), candidate(2), candidate(3)],
                 'cursor': {'start': 3, 'synthetic': True}, 'exhausted': False,
                 'coverage': {'synthetic': True, 'total': 9}}
        with patch('rt_agent.acquisition.discover', return_value=found) as discover, \
             patch('rt_agent.acquisition.acquire', side_effect=acquire_synthetic) as acquire, \
             patch('rt_agent.extraction.extract', side_effect=synthetic_extraction):
            worker.run_job(job)
        paused = store.job(job['id'])
        self.assertEqual('paused', paused['status'])
        self.assertEqual('budget_boundary', paused['error']['code'])
        self.assertEqual({'start': 3, 'synthetic': True}, paused['cursor'])
        self.assertEqual(1, paused['checkpoint']['processed'])
        self.assertEqual(2, len(paused['checkpoint']['pending']))
        self.assertFalse(paused['checkpoint']['exhausted'])
        self.assertEqual(1, acquire.call_count)
        self.assertEqual(1, discover.call_count)

    def test_resume_uses_pending_candidates_without_refetching_search_page(self):
        job = self.new_job()
        cp = {'pending': [candidate(20)], 'processed': 2, 'failures': [], 'exhausted': True,
              'coverage': {'synthetic': True, 'search_scope': 'one test page'}}
        store.checkpoint(job['id'], 'acquisition', cp, {'start': 3})
        store.control(job['id'], 'pause')
        resumed = store.control(job['id'], 'resume')
        with patch('rt_agent.acquisition.discover', side_effect=AssertionError('must preserve discovered page')), \
             patch('rt_agent.acquisition.acquire', side_effect=acquire_synthetic) as acquire, \
             patch('rt_agent.extraction.extract', side_effect=synthetic_extraction):
            worker.run_job(resumed)
        completed = store.job(job['id'])
        self.assertEqual('completed', completed['status'])
        self.assertEqual(3, completed['checkpoint']['processed'])
        self.assertEqual([], completed['checkpoint']['pending'])
        self.assertEqual(1, acquire.call_count)

    def test_restart_after_parse_checkpoint_does_not_download_document_again(self):
        job = self.new_job()
        document = synthetic_document()
        cp = {'pending': [candidate(30)], 'processed': 0, 'failures': [], 'exhausted': True,
              'document': document}
        store.checkpoint(job['id'], 'extraction', cp, {'start': 1})
        reconstructed_job = store.job(job['id'])
        with patch('rt_agent.acquisition.discover', side_effect=AssertionError('already discovered')), \
             patch('rt_agent.acquisition.acquire', side_effect=AssertionError('already acquired')), \
             patch('rt_agent.extraction.extract', side_effect=synthetic_extraction) as extract:
            worker.run_job(reconstructed_job)
        completed = store.job(job['id'])
        self.assertEqual('completed', completed['status'])
        self.assertEqual(1, extract.call_count)
        result = completed['checkpoint']['last_result']
        self.assertEqual(document['sections'][0]['text'], store.artifact(result['artifact_id'])['findings'][0]['quote'])

    def test_restart_after_ingest_before_checkpoint_is_idempotent(self):
        job = self.new_job()
        document = synthetic_document()
        extracted = synthetic_extraction(document)
        first = store.ingest(document, extracted, job['id'])
        cp = {'pending': [candidate(40)], 'processed': 0, 'failures': [], 'exhausted': True,
              'document': document, 'extraction': extracted}
        store.checkpoint(job['id'], 'validation_and_ingestion', cp, {'start': 1})
        with patch('rt_agent.acquisition.discover', side_effect=AssertionError('already discovered')), \
             patch('rt_agent.acquisition.acquire', side_effect=AssertionError('already acquired')), \
             patch('rt_agent.extraction.extract', side_effect=AssertionError('already extracted')):
            worker.run_job(store.job(job['id']))
        completed = store.job(job['id'])
        self.assertEqual('completed', completed['status'])
        last = completed['checkpoint']['last_result']
        self.assertFalse(last['changed'])
        self.assertEqual(first['version_id'], last['version_id'])
        self.assertEqual(1, len(store.artifact(first['artifact_id'])['versions']))

    def test_repeated_acquisition_failure_preserves_candidate_and_enters_dead_letter(self):
        job = self.new_job()
        cp = {'pending': [candidate(50)], 'processed': 0, 'failures': [], 'exhausted': True}
        store.checkpoint(job['id'], 'acquisition', cp, {'start': 1})
        with patch('rt_agent.acquisition.acquire', side_effect=ValueError('SYNTHETIC TEST unavailable')):
            for expected in ('retry_wait', 'retry_wait', 'dead_letter'):
                worker.run_job(store.job(job['id']))
                failed = store.job(job['id'])
                self.assertEqual(expected, failed['status'])
                self.assertEqual([candidate(50)], failed['checkpoint']['pending'])
                self.assertEqual(0, failed['checkpoint']['processed'])
        self.assertIsNone(store.one('SELECT id FROM research_artifacts WHERE artifact_key=%s',
                                    ('synthetic:worker:' + candidate(50)['url'],)))

    def test_rate_limit_after_three_attempts_keeps_durable_retry(self):
        job=self.new_job()
        cp={'pending':[candidate(501)],'processed':0,'failures':[],'exhausted':True,'candidate_retry':3}
        store.checkpoint(job['id'],'acquisition',cp,{'start':1})
        with patch('rt_agent.acquisition.acquire',side_effect=AcquisitionError('SYNTHETIC quota',code='rate_limited',retry_after=3600)):
            worker.run_job(store.job(job['id']))
        failed=store.job(job['id'])
        self.assertEqual('retry_wait',failed['status'])
        self.assertEqual(cp['pending'],failed['checkpoint']['pending'])
        self.assertGreaterEqual((failed['next_run_at']-failed['updated_at']).total_seconds(),3599)

    def test_recurring_source_unavailable_remains_scheduled_after_three_failures(self):
        job=store.create_job('continuous',{'provider':'official','url':'https://example.org/research'},
                             {'max_items':5,'max_seconds':30},86400)
        cp={'pending':[candidate(502)],'processed':0,'failures':[],'exhausted':True,'candidate_retry':3}
        store.checkpoint(job['id'],'acquisition',cp,{'start':1})
        with patch('rt_agent.acquisition.acquire',side_effect=AcquisitionError('SYNTHETIC unreadable',code='body_unavailable')):
            worker.run_job(store.job(job['id']))
        failed=store.job(job['id'])
        self.assertEqual('retry_wait',failed['status'])
        self.assertEqual(cp['pending'],failed['checkpoint']['pending'])

    def test_stop_before_execution_preserves_checkpoint_for_restart(self):
        job = self.new_job()
        cp = {'pending': [candidate(60)], 'processed': 0, 'failures': [], 'exhausted': True}
        store.checkpoint(job['id'], 'acquisition', cp, {'start': 1})
        stop = threading.Event()
        stop.set()
        with patch('rt_agent.acquisition.acquire', side_effect=AssertionError('stop requested')):
            worker.run_job(store.job(job['id']), stop)
        interrupted = store.job(job['id'])
        self.assertEqual('queued', interrupted['status'])
        self.assertEqual(cp, interrupted['checkpoint'])
        self.assertEqual({'start': 1}, interrupted['cursor'])

    def test_provider_retry_after_sets_minimum_queue_delay(self):
        job = self.new_job()
        cp = {'pending': [candidate(70)], 'processed': 0, 'failures': [], 'exhausted': True}
        store.checkpoint(job['id'], 'acquisition', cp, {'start': 1})
        error = AcquisitionError('SYNTHETIC TEST rate limit', code='rate_limited', retry_after=900)
        with patch('rt_agent.acquisition.acquire', side_effect=error):
            worker.run_job(store.job(job['id']))
        retry = store.job(job['id'])
        self.assertEqual('retry_wait', retry['status'])
        self.assertEqual('rate_limited', retry['error']['code'])
        self.assertGreaterEqual((retry['next_run_at'] - retry['updated_at']).total_seconds(), 899)
        self.assertEqual([candidate(70)], retry['checkpoint']['pending'])

    def test_explicit_dead_letter_resume_gets_fresh_retry_budget_without_losing_candidate(self):
        job = self.new_job()
        cp = {'pending': [candidate(80)], 'processed': 0, 'failures': [], 'exhausted': True,
              'candidate_retry': 3}
        store.checkpoint(job['id'], 'acquisition', cp, {'start': 1})
        store.one("UPDATE research_jobs SET status='dead_letter',retry_count=3 WHERE id=%s RETURNING id", (job['id'],))
        resumed = store.control(job['id'], 'resume')
        self.assertNotIn('candidate_retry', resumed['checkpoint'])
        self.assertEqual([candidate(80)], resumed['checkpoint']['pending'])
        with patch('rt_agent.acquisition.acquire', side_effect=ValueError('SYNTHETIC TEST still unavailable')):
            worker.run_job(resumed)
        retry = store.job(job['id'])
        self.assertEqual('retry_wait', retry['status'])
        self.assertEqual(1, retry['checkpoint']['candidate_retry'])

    def test_continuous_cycle_schedules_next_run_without_declaring_permanent_completion(self):
        job = store.create_job('continuous', {'provider': 'arxiv', 'query': 'SYNTHETIC TEST'},
                               {'max_items': 1, 'max_seconds': 30}, interval_seconds=7200)
        cp = {'pending': [], 'processed': 4, 'failures': [], 'exhausted': True,
              'coverage': {'synthetic': True}}
        store.checkpoint(job['id'], 'acquisition', cp, {'start': 4})
        with patch('rt_agent.acquisition.discover', side_effect=AssertionError('cycle already exhausted')):
            worker.run_job(store.job(job['id']))
        scheduled = store.job(job['id'])
        self.assertEqual('scheduled', scheduled['status'])
        self.assertEqual({}, scheduled['cursor'])
        self.assertEqual([], scheduled['checkpoint']['pending'])
        self.assertIn('last_cycle', scheduled['checkpoint'])
        self.assertGreater((scheduled['next_run_at'] - scheduled['updated_at']).total_seconds(), 7190)
