"""Synthetic monitoring scenarios against isolated, real PostgreSQL schemas.

Provider pages and changes here are explicitly synthetic. They test persistence,
coverage and scheduling behavior, never claim real-source or future-change proof.
No production tables are changed and all test schemas are retained for review.
"""
import copy
import json
from pathlib import Path
import sys
import threading
import unittest
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from psycopg.types.json import Jsonb
from test_store import IsolatedPostgresTest, synthetic_document, synthetic_extraction
from rt_agent import acquisition, monitor_store as ms, monitoring, store, worker


class MonitoringPersistenceTests(IsolatedPostgresTest):
    def test_later_organization_cycle_does_not_duplicate_repository_subscription(self):
        repository='https://github.com/Synthetic-'+uuid.uuid4().hex[:16]+'/Repo'
        first=ms.register('SYNTHETIC first discovery','github_repository',{'url':repository,'discovered_from':'SYNTHETIC-RUN-1'})
        second=ms.register('SYNTHETIC later discovery','github_repository',{'url':repository.lower()+'.git/','discovered_from':'SYNTHETIC-RUN-2'})
        self.assertEqual(first['id'],second['id'])
        self.assertEqual('SYNTHETIC-RUN-1',second['config']['discovered_from'])

    def setUp(self):
        # Only our dedicated synthetic schema is active through RT_TEST_SCHEMA.
        store.one('UPDATE monitor_subscriptions SET enabled=false RETURNING id')

    def paper(self, arxiv_id=None, version='v1', title=None, **metadata):
        if not arxiv_id:
            while True:
                arxiv_id = '9999.' + str(int(uuid.uuid4().hex[:8], 16) % 100000).zfill(5)
                if not store.one('SELECT id FROM research_candidates WHERE candidate_key=%s', ('arxiv:' + arxiv_id,)):
                    break
        identifier = arxiv_id + (version or '')
        return {'url': 'https://arxiv.org/abs/' + identifier, 'kind': 'paper',
                'title': title or 'SYNTHETIC TEST — research metadata, not actual discovery',
                'metadata': {'arxiv_id': identifier, 'abstract': 'SYNTHETIC TEST abstract only',
                             'synthetic': True, **metadata}}

    def page(self, candidates, cursor=None, exhausted=True, **coverage):
        return {'candidates': candidates, 'cursor': cursor or {}, 'exhausted': exhausted,
                'coverage': {'synthetic': True, 'endpoint': 'https://example.org/synthetic-provider', **coverage}}

    def monitor_job(self, provider='arxiv_api', **config):
        config = {'query': 'SYNTHETIC TEST ' + uuid.uuid4().hex, **config}
        monitor = ms.register('SYNTHETIC TEST monitor', provider, config, 86400)
        ms.schedule_due()
        monitor = store.one('SELECT * FROM monitor_subscriptions WHERE id=%s', (monitor['id'],))
        self.assertIsNotNone(monitor['active_job_id'])
        store.one("UPDATE research_jobs SET status='running' WHERE id=%s RETURNING id", (monitor['active_job_id'],))
        return store.job(monitor['active_job_id'])

    def test_whole_matching_page_persists_before_fulltext_selection(self):
        job = self.monitor_job(fulltext_policy={'enabled': True, 'max_per_cycle': 1, 'keywords': ['priority']})
        papers = [self.paper(title='SYNTHETIC priority candidate' if i == 0 else 'SYNTHETIC unranked candidate') for i in range(7)]
        original_queue = ms.queue_deep

        def assert_then_select(current_job, saved, limit):
            self.assertEqual(7, len(saved))
            for item in saved:
                row = store.one('SELECT * FROM research_candidates WHERE id=%s', (item['candidate_id'],))
                self.assertIsNotNone(row)
                self.assertEqual('metadata_only', row['status'])
            return original_queue(current_job, saved, limit)

        with patch('rt_agent.arxiv_monitor.discover', return_value=self.page(papers)), \
             patch.object(ms, 'queue_deep', side_effect=assert_then_select) as selector:
            worker.run_job(job)
        self.assertEqual('completed', store.job(job['id'])['status'])
        self.assertEqual(7, store.one('SELECT count(*) AS n FROM candidate_observations WHERE job_id=%s', (job['id'],))['n'])
        self.assertEqual(1, store.one("SELECT count(*) AS n FROM research_jobs WHERE scope->>'monitor_parent'=%s", (job['id'],))['n'])
        self.assertEqual(1, selector.call_count)
        self.assertEqual(0, store.one('SELECT count(*) AS n FROM research_artifacts')['n'])

    def test_duplicate_pages_keep_one_candidate_version_and_discovery_event(self):
        job = self.monitor_job()
        item = self.paper()
        found = self.page([item])
        first = ms.save_page(job, found)[0]
        replay = ms.save_page(job, copy.deepcopy(found))[0]
        self.assertEqual(first['candidate_id'], replay['candidate_id'])
        self.assertEqual(first['version_id'], replay['version_id'])
        self.assertEqual(1, store.one('SELECT count(*) AS n FROM candidate_versions WHERE candidate_id=%s', (first['candidate_id'],))['n'])
        self.assertEqual(1, store.one('SELECT count(*) AS n FROM candidate_observations WHERE job_id=%s', (job['id'],))['n'])
        self.assertEqual(1, store.one("SELECT count(*) AS n FROM monitor_change_events WHERE candidate_id=%s AND event_type='research_discovered'", (first['candidate_id'],))['n'])

    def test_lock_order_does_not_reorder_source_results_or_versions(self):
        job=self.monitor_job()
        seed=str(int(uuid.uuid4().hex[:8],16)%90000+10000)
        source=[self.paper('9999.'+seed,'v2'),self.paper('9998.'+seed,'v1'),self.paper('9999.'+seed,'v3')]
        saved=ms.save_page(job,self.page(source))
        self.assertEqual([ms.identity(c) for c in source],[(c['candidate_key'],c['version_label']) for c in saved])
        self.assertEqual([c['url'] for c in source],[c['candidate']['url'] for c in saved])
        self.assertEqual(saved[0]['candidate_id'],saved[2]['candidate_id'])
        self.assertNotEqual(saved[0]['version_id'],saved[2]['version_id'])

    def test_observation_scope_changes_do_not_invent_metadata_versions(self):
        job = self.monitor_job()
        item = self.paper(matching_scope={'window': 'SYNTHETIC first run'},
                          fetched_at='2026-01-01T00:00:00Z', discovered_on='https://example.org/first')
        first = ms.save_page(job, self.page([item]))[0]
        repeated = copy.deepcopy(item)
        repeated['metadata'].update(matching_scope={'window': 'SYNTHETIC next run'},
                                    fetched_at='2026-01-02T00:00:00Z', discovered_on='https://example.org/second')
        second = ms.save_page(job, self.page([repeated]))[0]
        self.assertEqual(first['candidate_id'], second['candidate_id'])
        self.assertEqual(first['version_id'], second['version_id'])
        self.assertEqual(1, store.one('SELECT count(*) AS n FROM candidate_versions WHERE candidate_id=%s', (first['candidate_id'],))['n'])

    def test_robotics_metadata_retained_while_default_deep_read_excludes_and_override_allows(self):
        job = self.monitor_job(fulltext_policy={'enabled': True})
        robot = self.paper(title='SYNTHETIC embodied robotics research')
        regular = self.paper(title='SYNTHETIC language inference research')
        saved = ms.save_page(job, self.page([robot, regular]))
        self.assertEqual(2, len(saved))
        selected = ms.queue_deep(job, saved, 10)
        self.assertEqual(1, len(selected))
        robot_id = saved[0]['candidate_id']
        self.assertEqual('excluded_robotics_boundary', store.one('SELECT status FROM research_candidates WHERE id=%s', (robot_id,))['status'])
        self.assertIsNotNone(store.one('SELECT id FROM candidate_versions WHERE candidate_id=%s', (robot_id,)))
        overridden = self.monitor_job(include_robotics=True, fulltext_policy={'enabled': True})
        selected_override = ms.queue_deep(overridden, saved, 10)
        self.assertEqual(1, len(selected_override))
        self.assertEqual('awaiting_fulltext', store.one('SELECT status FROM research_candidates WHERE id=%s', (robot_id,))['status'])

    def test_rss_unknown_then_api_v2_retains_one_work_and_both_observations(self):
        job = self.monitor_job()
        rss = self.paper(version=None)
        initial = ms.save_page(job, self.page([rss]))[0]
        api = copy.deepcopy(rss)
        api['url'] += 'v2'
        api['metadata']['arxiv_id'] += 'v2'
        api['metadata']['updated'] = '2026-01-02T00:00:00Z'
        api['metadata']['authors'] = [{'name': 'SYNTHETIC Author'}]
        updated = ms.save_page(job, self.page([api]))[0]
        self.assertEqual(initial['candidate_id'], updated['candidate_id'])
        self.assertNotEqual(initial['version_id'], updated['version_id'])
        row = store.one('SELECT * FROM research_candidates WHERE id=%s', (initial['candidate_id'],))
        self.assertEqual(updated['version_id'], row['current_metadata_version'])
        ms.save_page(job, self.page([rss]))
        row = store.one('SELECT * FROM research_candidates WHERE id=%s', (initial['candidate_id'],))
        self.assertEqual(updated['version_id'], row['current_metadata_version'])
        self.assertEqual(2, store.one('SELECT count(*) AS n FROM candidate_versions WHERE candidate_id=%s', (row['id'],))['n'])

    def test_scheduler_keeps_single_active_run_and_waits_for_next_interval(self):
        monitor = ms.register('SYNTHETIC scheduler', 'arxiv_api', {'query': uuid.uuid4().hex}, 86400)
        ms.schedule_due()
        first = store.one('SELECT * FROM monitor_subscriptions WHERE id=%s', (monitor['id'],))
        ms.schedule_due()
        self.assertEqual(1, store.one('SELECT count(*) AS n FROM monitor_runs WHERE monitor_id=%s', (monitor['id'],))['n'])
        job = store.job(first['active_job_id'])
        ms.complete(job, {'pages': 1, 'metadata_seen': 0, 'coverage': {'synthetic': True}})
        finished = store.one('SELECT *,next_due_at>now() AS future FROM monitor_subscriptions WHERE id=%s', (monitor['id'],))
        self.assertIsNone(finished['active_job_id'])
        self.assertTrue(finished['future'])
        ms.schedule_due()
        self.assertEqual(1, store.one('SELECT count(*) AS n FROM monitor_runs WHERE monitor_id=%s', (monitor['id'],))['n'])

    def test_four_page_budget_auto_queues_then_resumes_without_manual_action(self):
        job = self.monitor_job()
        pages = [self.page([self.paper()], {'offset': i + 1}, False) for i in range(4)]
        with patch('rt_agent.arxiv_monitor.discover', side_effect=pages):
            worker.run_job(job)
        queued = store.job(job['id'])
        self.assertEqual('queued', queued['status'])
        self.assertEqual('automatic_continuation', queued['stage'])
        self.assertEqual('queued', store.one('SELECT status FROM monitor_runs WHERE id=%s', (job['id'],))['status'])
        self.assertEqual({'offset': 4}, queued['cursor'])
        self.assertEqual(4, queued['checkpoint']['metadata_seen'])
        captured_cursors = []

        def resume(scope, cursor, limit):
            captured_cursors.append(cursor)
            return self.page([self.paper()], {'offset': 5}, True)

        with patch('rt_agent.arxiv_monitor.discover', side_effect=resume):
            worker.run_job(queued)
        self.assertEqual([{'offset': 4}], captured_cursors)
        self.assertEqual('completed', store.job(job['id'])['status'])
        self.assertEqual(5, store.job(job['id'])['checkpoint']['metadata_seen'])

    def test_failure_after_saved_page_retries_from_persisted_cursor(self):
        job = self.monitor_job()
        first = self.page([self.paper()], {'offset': 50}, False)
        error = acquisition.AcquisitionError('SYNTHETIC rate limit', code='rate_limited', retry_after=900)
        with patch('rt_agent.arxiv_monitor.discover', side_effect=[first, error]):
            worker.run_job(job)
        retry = store.job(job['id'])
        self.assertEqual('retry_wait', retry['status'])
        self.assertEqual('retry_wait', store.one('SELECT status FROM monitor_runs WHERE id=%s', (job['id'],))['status'])
        self.assertEqual({'offset': 50}, retry['cursor'])
        self.assertEqual(1, retry['checkpoint']['metadata_seen'])
        self.assertGreaterEqual((retry['next_run_at'] - retry['updated_at']).total_seconds(), 899)
        with patch('rt_agent.arxiv_monitor.discover', return_value=self.page([self.paper()], {'offset': 100})) as discover:
            worker.run_job(retry)
        self.assertEqual({'offset': 50}, discover.call_args.args[1])
        self.assertEqual('completed', store.job(job['id'])['status'])

    def test_official_frontier_is_finite_and_never_claims_all_institution_history(self):
        links = [
            {'url': 'https://example.org/research/a', 'text': 'SYNTHETIC Research A'},
            {'url': 'https://example.org/research/b', 'text': 'SYNTHETIC Research B'},
            {'url': 'https://arxiv.org/abs/9999.12345v1', 'text': 'SYNTHETIC paper'},
            {'url': 'https://github.com/example/project', 'text': 'SYNTHETIC code'},
        ]
        payload = {'url': 'https://example.org/research', 'body': b'SYNTHETIC HTML',
                   'raw_sha256': 'synthetic-hash', 'raw_path': 'SYNTHETIC_TEST_ONLY'}
        with patch.object(acquisition, 'fetch', return_value=payload), \
             patch.object(acquisition, 'parse_html', return_value={'title': 'SYNTHETIC research index', 'links': links}):
            found = monitoring.official_page({'url': payload['url'], 'publication_pages': 2}, {})
        self.assertEqual(1, len(found['cursor']['frontier']))
        self.assertFalse(found['coverage']['history_exhaustive'])
        self.assertFalse(found['exhausted'])
        self.assertTrue(any(c['kind'] == 'paper' for c in found['candidates']))
        self.assertTrue(any(c['kind'] == 'repository' for c in found['candidates']))
        self.assertTrue(all(c['metadata']['identity_status'] == 'source_link_pending_review' for c in found['candidates']))

    def test_initial_snapshot_is_baseline_then_changed_hash_generates_update(self):
        job = self.monitor_job(provider='official_publications', url='https://example.org/research')
        baseline = {'source_url': 'https://example.org/research', 'raw_sha256': 'synthetic-hash-1',
                    'raw_path': 'SYNTHETIC_FILE_1', 'version': 'sha256:synthetic-hash-1', 'links': []}
        first = self.page([], {'frontier': []})
        first['snapshot'] = baseline
        with patch.object(monitoring, 'official_page', return_value=first):
            worker.run_job(job)
        self.assertEqual(1, store.one("SELECT count(*) AS n FROM monitor_change_events WHERE job_id=%s AND event_type='initial_observation'", (job['id'],))['n'])
        self.assertEqual(0, store.one("SELECT count(*) AS n FROM monitor_change_events WHERE job_id=%s AND event_type='official_page_changed'", (job['id'],))['n'])
        monitor_id = job['scope']['monitor_id']
        store.one('UPDATE monitor_subscriptions SET next_due_at=now() WHERE id=%s RETURNING id', (monitor_id,))
        ms.schedule_due()
        second_job_id = store.one('SELECT active_job_id FROM monitor_subscriptions WHERE id=%s', (monitor_id,))['active_job_id']
        changed = copy.deepcopy(first)
        changed['snapshot'].update(raw_sha256='synthetic-hash-2', raw_path='SYNTHETIC_FILE_2', version='sha256:synthetic-hash-2',
                                   links=[{'url': 'https://example.org/research/new', 'text': 'SYNTHETIC new research'}])
        with patch.object(monitoring, 'official_page', return_value=changed):
            worker.run_job(store.job(second_job_id))
        event = store.one("SELECT * FROM monitor_change_events WHERE job_id=%s AND event_type='official_page_changed'", (second_job_id,))
        self.assertIsNotNone(event)
        self.assertEqual('pending_technical_review', event['payload']['status'])
        self.assertEqual('synthetic-hash-2', event['evidence']['quote'])
        self.assertEqual(1, len(event['payload']['new_links']))

    def test_same_author_name_keeps_distinct_observations_and_no_company_inference(self):
        job = self.monitor_job()
        authors = [{'name': 'SYNTHETIC Same Name', 'affiliation': 'SYNTHETIC University'}]
        saved = ms.save_page(job, self.page([self.paper(authors=authors), self.paper(authors=authors)]))
        entities = store.rows('''SELECT e.* FROM research_entities e JOIN research_entity_evidence proof ON proof.entity_id=e.id
                              WHERE e.entity_type='person' AND proof.candidate_id=ANY(%s)''', ([item['candidate_id'] for item in saved],))
        self.assertEqual(2, len(entities))
        self.assertEqual(2, len({row['identity_key'] for row in entities}))
        self.assertTrue(all(row['identity_status'] == 'unverified' for row in entities))
        self.assertEqual(0, store.one('SELECT count(*) AS n FROM paper_code_links WHERE paper_key=ANY(%s)',
                                     ([item['candidate_key'] for item in saved],))['n'])

    def test_provider_partition_gap_queues_children_without_marking_covered(self):
        job = self.monitor_job(provider='github_search')
        found = self.page([self.paper()], {'page': 10}, False, needs_partition=True, total_reported=5000)
        with patch('rt_agent.github_monitor.discover_search', return_value=found):
            worker.run_job(job)
        row = store.job(job['id'])
        self.assertEqual('retry_wait', row['status'])
        self.assertEqual('partition_children_pending', row['error']['code'])
        children=row['checkpoint']['github_partition_children']
        self.assertTrue(children)
        self.assertTrue(all(child['role']=='github' and child['state']=='queued' for child in
                            store.rows('SELECT role,state FROM pipeline_queue WHERE id=ANY(%s)',(children,))))
        self.assertIsNone(store.one('SELECT last_success_at FROM monitor_subscriptions WHERE id=%s', (job['scope']['monitor_id'],))['last_success_at'])

    def test_stopped_monitor_retains_cursor_and_remains_automatically_queueable(self):
        job = self.monitor_job()
        store.checkpoint(job['id'], 'metadata_persisted', {'pages': 1, 'metadata_seen': 50, 'deep_jobs': [], 'retry': 0}, {'offset': 50})
        stop = threading.Event()
        stop.set()
        with patch('rt_agent.arxiv_monitor.discover', side_effect=AssertionError('Stopped worker must not fetch')):
            worker.run_job(store.job(job['id']), stop)
        row = store.job(job['id'])
        self.assertEqual('queued', row['status'])
        self.assertEqual({'offset': 50}, row['cursor'])
        self.assertEqual(50, row['checkpoint']['metadata_seen'])

    def test_first_cycle_is_not_reported_as_sustained_monitoring_health(self):
        source_id = 'synthetic-' + uuid.uuid4().hex
        store.one('INSERT INTO source_registry(id,config,states) VALUES(%s,%s,%s) RETURNING id',
                  (source_id, Jsonb({'name': 'SYNTHETIC source'}), Jsonb({'registered': True})))
        monitor = ms.register('SYNTHETIC health', 'arxiv_api', {'query': uuid.uuid4().hex}, 86400, source_id)
        ms.schedule_due()
        first_id = store.one('SELECT active_job_id FROM monitor_subscriptions WHERE id=%s', (monitor['id'],))['active_job_id']
        ms.complete(store.job(first_id), {'pages': 1, 'metadata_seen': 0, 'coverage': {'synthetic': True}})
        first_states = store.one('SELECT states FROM source_registry WHERE id=%s', (source_id,))['states']
        self.assertTrue(first_states['metadata_searchable'])
        self.assertFalse(first_states['continuous_updates'])
        store.one('UPDATE monitor_subscriptions SET next_due_at=now() WHERE id=%s RETURNING id', (monitor['id'],))
        ms.schedule_due()
        second_id = store.one('SELECT active_job_id FROM monitor_subscriptions WHERE id=%s', (monitor['id'],))['active_job_id']
        self.assertNotEqual(first_id, second_id)
        ms.complete(store.job(second_id), {'pages': 1, 'metadata_seen': 0, 'coverage': {'synthetic': True}})
        self.assertTrue(store.one('SELECT states FROM source_registry WHERE id=%s', (source_id,))['states']['continuous_updates'])

    def test_code_assessment_ledger_retains_prior_evidence_without_pending_downgrade(self):
        paper_key = 'arxiv:' + self.paper()['metadata']['arxiv_id'].removesuffix('v1')
        repo_key = 'github-name:example/synthetic-' + uuid.uuid4().hex
        first_job = self.new_job()
        initial_signals = ['paper_links_to_repository']
        initial_evidence = [{'source_url': 'https://example.org/synthetic-paper', 'version': 'v1',
                             'quote': 'SYNTHETIC original paper code link', 'locator': {'section': 'Method'}}]
        with store.connection() as conn:
            link_id = ms.save_code_assessment(conn, paper_key, repo_key, 'unverified_repository',
                                              initial_signals, initial_evidence, first_job['id'])
        second_job = self.new_job()
        official_signals = initial_signals + ['repository_cites_exact_paper']
        official_evidence = initial_evidence + [{'source_url': 'https://github.com/example/synthetic/blob/SYNTHETIC/README.md',
                                                'version': 'SYNTHETIC-COMMIT', 'quote': 'SYNTHETIC mutual declaration',
                                                'locator': {'path': 'README.md', 'line_start': 1}}]
        with store.connection() as conn:
            promoted_id = ms.save_code_assessment(conn, paper_key, repo_key, 'official_implementation',
                                                  official_signals, official_evidence, second_job['id'])
        self.assertEqual(link_id, promoted_id)
        third_job = self.new_job()
        pending_evidence = [{'source_url': 'https://example.org/synthetic-index',
                             'quote': 'SYNTHETIC later weak link', 'locator': {'href': '/code'}}]
        for _ in range(2):
            with store.connection() as conn:
                ms.save_code_assessment(conn, paper_key, repo_key, 'unverified_repository',
                                        ['weak_index_link'], pending_evidence, third_job['id'])
        current = store.one('SELECT * FROM paper_code_links WHERE id=%s', (link_id,))
        self.assertEqual('official_implementation', current['status'])
        self.assertEqual(official_evidence, current['evidence'])
        ledger = store.rows('SELECT * FROM paper_code_assessments WHERE link_id=%s', (link_id,))
        self.assertEqual(3, len(ledger))
        self.assertTrue(any(row['evidence'] == initial_evidence and row['job_id'] == first_job['id'] for row in ledger))
        self.assertTrue(any(row['evidence'] == official_evidence and row['job_id'] == second_job['id'] for row in ledger))
        self.assertTrue(any(row['evidence'] == pending_evidence and row['job_id'] == third_job['id'] for row in ledger))

    def test_publisher_link_records_pending_organization_evidence_without_ip_inference(self):
        source_id = 'synthetic-publisher-' + uuid.uuid4().hex
        source_url = 'https://example.org/synthetic-research'
        store.one('INSERT INTO source_registry(id,config,states) VALUES(%s,%s,%s) RETURNING id',
                  (source_id, Jsonb({'category': '07｜SYNTHETIC official publishers',
                                    'name': 'SYNTHETIC Publisher Organization', 'original_url': source_url}),
                   Jsonb({'registered': True})))
        job = self.new_job()
        job['scope']['source_id'] = source_id
        candidate = self.paper(link_locator={'href': '/synthetic-paper'})
        saved = ms.save_page(job, self.page([candidate], endpoint=source_url))[0]
        rows = store.rows('''SELECT relation.*,entity.entity_type,entity.identity_status FROM research_entity_evidence relation
                            JOIN research_entities entity ON entity.id=relation.entity_id WHERE relation.candidate_id=%s''',
                          (saved['candidate_id'],))
        self.assertEqual(1, len(rows))
        proof = rows[0]
        self.assertEqual('organization', proof['entity_type'])
        self.assertEqual('unverified', proof['identity_status'])
        self.assertEqual('official_source_links_research', proof['relation_type'])
        self.assertEqual('source_reported_pending_review', proof['status'])
        self.assertEqual(source_url, proof['evidence']['source_url'])
        self.assertEqual(candidate['url'], proof['evidence']['target_url'])
        self.assertIn('no authorship', proof['evidence']['claim_boundary'])
        self.assertIn('IP inference', proof['evidence']['claim_boundary'])


if __name__ == '__main__':
    unittest.main()
