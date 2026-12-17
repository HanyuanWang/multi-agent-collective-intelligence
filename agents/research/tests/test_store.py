"""Real PostgreSQL integrity tests in a unique, explicitly synthetic schema.

No production tables are read or changed. Test records are retained in their own
schema so results can be inspected; there is no database/table deletion here.
"""
import copy
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import sys
import unittest
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(ROOT)]
import psycopg
from psycopg import sql
from dotenv import dotenv_values
from rt_agent import store
from rt_agent import extraction


def synthetic_document(key=None, version='v1', text=None):
    text = text or 'SYNTHETIC TEST: The method uses a small deterministic graph for evaluation.'
    return {
        'artifact_key': key or 'synthetic:test:' + uuid.uuid4().hex,
        'kind': 'paper',
        'title': 'SYNTHETIC TEST — not a real research result',
        'source_url': 'https://example.org/synthetic-test',
        'version': version,
        'metadata': {'synthetic': True, 'authors': ['Same Name']},
        'raw_sha256': hashlib.sha256(text.encode()).hexdigest(),
        'content_status': 'partial_text',
        'sections': [{'heading': 'Method', 'text': text, 'locator': {'section': 'Method'}}],
        'gaps': ['SYNTHETIC TEST: no real acquisition performed'],
        'coverage': {'synthetic': True},
    }


def synthetic_extraction(document):
    return {
        'findings': [{
            'kind': 'method',
            'statement': 'SYNTHETIC TEST — source report only',
            'quote': document['sections'][0]['text'],
            'locator': document['sections'][0]['locator'],
            'claim_type': 'author_reported',
        }],
        'experiments': [],
        'relations': [],
        'gaps': ['SYNTHETIC TEST'],
        'analysis_status': 'extractive_only',
    }


class IsolatedPostgresTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dsn = os.environ.get('RT_DATABASE_URL') or dotenv_values(ROOT / '.env').get('RT_DATABASE_URL')
        if not dsn:
            raise unittest.SkipTest('RT_DATABASE_URL missing; real PostgreSQL integration tests not run')
        cls.schema = 'rt_test_' + uuid.uuid4().hex
        # sql.Identifier ensures the test schema is never interpreted as SQL.
        with psycopg.connect(dsn, connect_timeout=5) as conn:
            conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(cls.schema)))
        cls.environment = patch.dict(os.environ, {'RT_DATABASE_URL': dsn, 'RT_TEST_SCHEMA': cls.schema})
        cls.environment.start()
        cls.addClassCleanup(cls.environment.stop)
        store.migrate()
        print('Retained synthetic PostgreSQL test schema:', cls.schema)

    def new_job(self):
        return store.create_job('on_demand', {'provider': 'arxiv', 'query': 'SYNTHETIC TEST'},
                                {'max_items': 1, 'max_seconds': 20})


class StoreIntegrityTests(IsolatedPostgresTest):
    def test_cached_reparse_preserves_acquisition_freshness_and_real_check_can_advance(self):
        document = synthetic_document()
        document['fetched_at'] = '2026-01-01T00:00:00+00:00'
        document['extractor_version'] = 'SYNTHETIC-parser-v1'
        extracted = synthetic_extraction(document)
        extracted['extractor_version'] = 'SYNTHETIC-extractor-v1'
        first = store.ingest(document, extracted, self.new_job()['id'])
        original_check = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(original_check, store.artifact(first['artifact_id'])['latest_successful_check_at'])

        cached = copy.deepcopy(document)
        cached['extractor_version'] = 'SYNTHETIC-parser-v2'
        with patch.object(store, 'timestamp', return_value='2026-11-03T00:00:00+00:00'):
            reparsed = store.ingest(cached, extracted, self.new_job()['id'])
        detail = store.artifact(first['artifact_id'])
        self.assertTrue(reparsed['changed'])
        self.assertEqual(2, len(detail['versions']))
        self.assertEqual(original_check, detail['latest_successful_check_at'])
        data_as_of = detail['data_as_of']
        if isinstance(data_as_of, str):
            data_as_of = datetime.fromisoformat(data_as_of.replace('Z', '+00:00'))
        self.assertEqual(original_check, data_as_of)

        # Re-reading an older cache must not regress the known real check time.
        cached['fetched_at'] = '2025-12-01T00:00:00+00:00'
        store.ingest(cached, extracted, self.new_job()['id'])
        self.assertEqual(original_check, store.artifact(first['artifact_id'])['latest_successful_check_at'])
        # An actual later unchanged response can advance freshness without a fake version.
        cached['fetched_at'] = '2026-01-02T00:00:00+00:00'
        unchanged = store.ingest(cached, extracted, self.new_job()['id'])
        self.assertFalse(unchanged['changed'])
        self.assertEqual(datetime(2026, 1, 2, tzinfo=timezone.utc),
                         store.artifact(first['artifact_id'])['latest_successful_check_at'])

    def test_idempotent_reingestion_preserves_single_work_version_and_event(self):
        document = synthetic_document()
        extracted = synthetic_extraction(document)
        job = self.new_job()
        first = store.ingest(document, extracted, job['id'])
        second = store.ingest(copy.deepcopy(document), copy.deepcopy(extracted), job['id'])
        self.assertTrue(first['changed'])
        self.assertFalse(second['changed'])
        self.assertEqual(first['artifact_id'], second['artifact_id'])
        self.assertEqual(first['version_id'], second['version_id'])
        self.assertEqual(1, store.one('SELECT count(*) AS n FROM artifact_versions WHERE artifact_id=%s',
                                     (first['artifact_id'],))['n'])
        self.assertEqual(1, store.one('SELECT count(*) AS n FROM change_events WHERE artifact_id=%s',
                                     (first['artifact_id'],))['n'])

    def test_new_version_preserves_historical_evidence_and_deduplicated_work(self):
        first_document = synthetic_document()
        job = self.new_job()
        first = store.ingest(first_document, synthetic_extraction(first_document), job['id'])
        second_document = synthetic_document(first_document['artifact_key'], 'v2',
                                             'SYNTHETIC TEST: The revised method uses two deterministic graphs.')
        second = store.ingest(second_document, synthetic_extraction(second_document), job['id'])
        self.assertEqual(first['artifact_id'], second['artifact_id'])
        self.assertNotEqual(first['version_id'], second['version_id'])
        detail = store.artifact(first['artifact_id'])
        self.assertEqual(second['version_id'], detail['current_version'])
        self.assertEqual(2, len(detail['versions']))
        original_evidence = store.one('SELECT * FROM evidence WHERE version_id=%s', (first['version_id'],))
        self.assertEqual(first_document['sections'][0]['text'], original_evidence['quote'])
        event = store.one("SELECT * FROM change_events WHERE version_id=%s", (second['version_id'],))
        self.assertEqual(first['version_id'], event['details']['previous_version_id'])

    def test_quote_not_in_acquired_document_cannot_become_evidence(self):
        document = synthetic_document()
        extracted = synthetic_extraction(document)
        extracted['findings'].append({
            'kind': 'result', 'statement': 'SYNTHETIC INVALID: 100% success',
            'quote': 'This claim is absent from the acquired document.', 'locator': {'section': 'Results'},
        })
        result = store.ingest(document, extracted, self.new_job()['id'])
        detail = store.artifact(result['artifact_id'])
        self.assertEqual(1, len(detail['findings']))
        self.assertEqual(document['sections'][0]['text'], detail['findings'][0]['quote'])
        self.assertEqual('source_quote_matched', detail['findings'][0]['verification_status'])
        self.assertEqual([], detail['experiments'])
        listing = next(item for item in store.artifacts() if item['id'] == result['artifact_id'])
        self.assertEqual(1, len(listing['findings']))
        self.assertNotIn('SYNTHETIC INVALID', listing['findings'][0]['statement'])

    def test_older_paper_version_is_preserved_without_regressing_current_version(self):
        document = synthetic_document(version='2601.00001v2')
        job = self.new_job()
        latest = store.ingest(document, synthetic_extraction(document), job['id'])
        older_document = synthetic_document(document['artifact_key'], '2601.00001v1',
                                             'SYNTHETIC TEST: This is an older manuscript version.')
        older = store.ingest(older_document, synthetic_extraction(older_document), job['id'])
        detail = store.artifact(latest['artifact_id'])
        self.assertEqual(latest['version_id'], detail['current_version'])
        self.assertEqual(2, len(detail['versions']))
        self.assertNotEqual(latest['version_id'], older['version_id'])
        self.assertIsNotNone(store.one('SELECT id FROM evidence WHERE version_id=%s', (older['version_id'],)))

    def test_link_relations_preserve_distinct_targets_and_link_evidence(self):
        document = synthetic_document()
        targets = ['https://github.com/synthetic-test/repo-one', 'https://github.com/synthetic-test/repo-two']
        document['links'] = [{'url': target, 'text': 'SYNTHETIC TEST code link',
                              'locator': {'type': 'html_link', 'section': 'Method'}} for target in targets]
        extracted = synthetic_extraction(document)
        extracted['relations'] = [{'relation_type': 'source_links_to', 'target_url': target,
                                   'status': 'pending_review', 'official_implementation': False} for target in targets]
        result = store.ingest(document, extracted, self.new_job()['id'])
        relations = store.artifact(result['artifact_id'])['relations']
        self.assertEqual(set(targets), {relation['target'] for relation in relations})
        self.assertEqual(2, len(relations))
        for relation in relations:
            self.assertEqual('pending_review', relation['status'])
            self.assertIsNotNone(relation['evidence_id'])
            evidence = store.one('SELECT * FROM evidence WHERE id=%s', (relation['evidence_id'],))
            self.assertEqual(result['version_id'], evidence['version_id'])
            self.assertEqual(relation['target'], evidence['locator']['target_url'])
            self.assertEqual('explicit_link', evidence['claim_type'])

    def test_failed_fulltext_refresh_cannot_replace_readable_same_version(self):
        document = synthetic_document(version='v3')
        document['content_status'] = 'fulltext_acquired'
        job = self.new_job()
        readable = store.ingest(document, synthetic_extraction(document), job['id'])
        failed_refresh = copy.deepcopy(document)
        failed_refresh.update({'content_status': 'metadata_only', 'sections': [], 'raw_sha256': '',
                               'gaps': ['SYNTHETIC TEST: HTML and PDF access temporarily failed']})
        attempt = store.ingest(failed_refresh, {'findings': [], 'experiments': [], 'relations': [],
                                              'gaps': failed_refresh['gaps'], 'analysis_status': 'not_analyzed'}, job['id'])
        detail = store.artifact(readable['artifact_id'])
        self.assertEqual(readable['version_id'], detail['current_version'])
        self.assertEqual('fulltext_acquired', detail['content_status'])
        self.assertEqual(1, len(detail['findings']))
        self.assertNotEqual(readable['version_id'], attempt['version_id'])
        self.assertEqual(2, len(detail['versions']))

    def test_parser_and_extractor_upgrade_reprocess_same_raw_without_duplicate_work(self):
        document = synthetic_document()
        document['extractor_version'] = 'SYNTHETIC-sections-v1'
        extracted = synthetic_extraction(document)
        extracted['extractor_version'] = 'SYNTHETIC-findings-v1'
        job = self.new_job()
        first = store.ingest(document, extracted, job['id'])
        document['extractor_version'] = 'SYNTHETIC-sections-v2'
        parser_upgrade = store.ingest(document, extracted, job['id'])
        extracted['extractor_version'] = 'SYNTHETIC-findings-v2'
        extractor_upgrade = store.ingest(document, extracted, job['id'])
        repeated = store.ingest(document, extracted, job['id'])
        self.assertEqual(first['artifact_id'], parser_upgrade['artifact_id'])
        self.assertEqual(first['artifact_id'], extractor_upgrade['artifact_id'])
        self.assertNotEqual(first['version_id'], parser_upgrade['version_id'])
        self.assertNotEqual(parser_upgrade['version_id'], extractor_upgrade['version_id'])
        self.assertFalse(repeated['changed'])
        self.assertEqual(extractor_upgrade['version_id'], repeated['version_id'])
        versions = store.artifact(first['artifact_id'])['versions']
        self.assertEqual(3, len(versions))
        self.assertEqual(1, len({version['raw_sha256'] for version in versions}))
        self.assertEqual(3, len({version['extractor_version'] for version in versions}))

    def test_ingest_failure_rolls_back_artifact_version_evidence_atomically(self):
        document = synthetic_document()
        extracted = synthetic_extraction(document)
        del extracted['findings'][0]['kind']
        with self.assertRaises((KeyError, ValueError)):
            store.ingest(document, extracted, self.new_job()['id'])
        self.assertIsNone(store.one('SELECT id FROM research_artifacts WHERE artifact_key=%s',
                                    (document['artifact_key'],)))

    def test_author_name_alone_does_not_merge_works_or_create_company_relationship(self):
        first_document = synthetic_document()
        second_document = synthetic_document()
        job = self.new_job()
        first = store.ingest(first_document, synthetic_extraction(first_document), job['id'])
        second = store.ingest(second_document, synthetic_extraction(second_document), job['id'])
        self.assertNotEqual(first['artifact_id'], second['artifact_id'])
        self.assertEqual([], store.artifact(first['artifact_id'])['relations'])
        self.assertEqual([], store.artifact(second['artifact_id'])['relations'])

    def test_checkpoint_and_pause_resume_preserve_cursor_and_pending_candidate(self):
        job = self.new_job()
        checkpoint = {'pending': [{'url': 'https://example.org/synthetic-test', 'synthetic': True}],
                      'completed': 2, 'discovery_exhausted': False}
        cursor = {'start': 5, 'synthetic': True}
        store.checkpoint(job['id'], 'acquisition', checkpoint, cursor)
        paused = store.control(job['id'], 'pause')
        self.assertEqual('paused', paused['status'])
        resumed = store.control(job['id'], 'resume')
        self.assertEqual('queued', resumed['status'])
        self.assertEqual(checkpoint, resumed['checkpoint'])
        self.assertEqual(cursor, resumed['cursor'])
        self.assertEqual(1, store.one('SELECT count(*) AS n FROM job_checkpoints WHERE job_id=%s',
                                     (job['id'],))['n'])

    def test_running_pause_is_requested_then_checkpoint_is_retained(self):
        job = self.new_job()
        store.one("UPDATE research_jobs SET status='running' WHERE id=%s RETURNING id", (job['id'],))
        paused = store.control(job['id'], 'pause')
        self.assertEqual('running', paused['status'])
        self.assertEqual('pause', paused['requested_action'])

    def test_completed_and_cancelled_jobs_cannot_resume(self):
        for terminal in ('completed', 'cancelled'):
            job = self.new_job()
            store.one('UPDATE research_jobs SET status=%s WHERE id=%s RETURNING id', (terminal, job['id']))
            with self.assertRaises(ValueError):
                store.control(job['id'], 'resume')

    def test_source_readable_is_separate_from_fulltext_structuring_and_monitoring(self):
        store.import_sources()
        source = store.sources()[0]
        store.check_source(source['source_id'], self.new_job()['id'], 'success', {'synthetic': True})
        updated = store.one('SELECT * FROM source_registry WHERE id=%s', (source['source_id'],))
        self.assertTrue(updated['states']['registered'])
        self.assertTrue(updated['states']['entry_readable'])
        self.assertFalse(updated['states']['fulltext_available'])
        self.assertFalse(updated['states']['structured'])
        self.assertFalse(updated['states']['continuous_updates'])
        store.check_source(source['source_id'], self.new_job()['id'], 'failed',
                           {'error': 'SYNTHETIC TEST rate limit', 'synthetic': True})
        updated = store.one('SELECT * FROM source_registry WHERE id=%s', (source['source_id'],))
        self.assertIn('SYNTHETIC TEST', updated['last_failure']['error'])
        self.assertIsNotNone(updated['last_success_at'])

    def test_invalid_test_schema_is_rejected_before_connection(self):
        with patch.dict(os.environ, {'RT_TEST_SCHEMA': 'public'}):
            with self.assertRaisesRegex(RuntimeError, 'Invalid isolated test schema'):
                with store.connection():
                    pass

    def test_table_metric_candidate_keeps_author_origin_and_unverified_conditions(self):
        document = synthetic_document()
        document['sections'] = [{
            'heading': 'SYNTHETIC TEST Table 1: Results',
            'text': 'Model | BLEU\nSYNTHETIC TEST Model | 34.5',
            'locator': {'type': 'html', 'table': 'synthetic-table-1', 'table_kind': 'data',
                        'rows': [['Model', 'BLEU'], ['SYNTHETIC TEST Model', '34.5']]},
        }]
        extracted = extraction.extract(document)
        self.assertEqual(1, len(extracted['experiments']))
        ingested = store.ingest(document, extracted, self.new_job()['id'])
        detail = store.artifact(ingested['artifact_id'])
        self.assertEqual(1, len(detail['experiments']))
        experiment = detail['experiments'][0]
        self.assertEqual(34.5, experiment['data']['value'])
        self.assertEqual('BLEU', experiment['data']['metric'])
        self.assertEqual('author_reported', experiment['data']['result_origin'])
        self.assertEqual('temporarily_not_comparable', experiment['data']['comparison_status'])
        self.assertEqual('table_transcription_pending_review', experiment['data']['verification_status'])
        self.assertIsNone(experiment['data']['dataset'])
        self.assertIsNone(experiment['data']['hardware'])
        evidence = store.one('SELECT * FROM evidence WHERE id=%s', (experiment['evidence_id'],))
        self.assertIn(evidence['quote'], document['sections'][0]['text'])
        self.assertEqual(2, evidence['locator']['row'])
        self.assertEqual(2, evidence['locator']['column'])


if __name__ == '__main__':
    unittest.main()
