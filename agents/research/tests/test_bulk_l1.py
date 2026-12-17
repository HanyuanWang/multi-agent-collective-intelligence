"""Real COPY/upsert/rollback tests in a retained, isolated synthetic PG schema."""
import copy
import gzip
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import uuid
import threading
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from unittest.mock import patch

from tests.test_store import IsolatedPostgresTest
from psycopg.types.json import Jsonb
from rt_agent import bulk_l1, history, monitor_store as ms, store


class BulkL1Tests(IsolatedPostgresTest):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='rt-synthetic-bulk-l1-'))
        self.environment = patch.dict(os.environ, {'RT_BULK_DIR': str(self.root), 'RT_BULK_L1_BATCH_SIZE': '1000'})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.sid = 'synthetic-' + uuid.uuid4().hex
        self.manifest = {'dataset': 'Cornell-University/arxiv', 'dataset_version': 310,
                         'source_url': 'https://www.kaggle.com/datasets/Cornell-University/arxiv/versions/310',
                         'expected_archive_bytes': 123, 'expected_member_bytes': 20000000,
                         'member_name': 'arxiv-metadata-oai-snapshot.json'}
        store.one('''INSERT INTO bulk_snapshot_assets(id,source_manifest,archive_path,partial_path,archive_sha256,
          archive_bytes,downloaded_bytes,member_name,member_uncompressed_bytes,member_crc32,state,verified_at)
          VALUES(%s,%s,%s,%s,%s,123,123,%s,20000000,123,'verified',now()) RETURNING id''',
                  (self.sid, Jsonb(self.manifest), str(self.root / 'synthetic.zip'), str(self.root / 'synthetic.part'),
                   'a' * 64, self.manifest['member_name']))
        self.job = self.new_job()

    def candidate(self, number=1, version=3, first='2025-01-04'):
        # Per-test IDs remain parseable arXiv identifiers without real records.
        aid = '2610.' + str(10000 + (int(hashlib.sha256(self.sid.encode()).hexdigest()[:8], 16) + number) % 90000)
        url = 'https://arxiv.org/abs/' + aid + 'v' + str(version)
        versions = [{'version': 'v1', 'date': first + 'T12:00:00+00:00'}]
        if version > 1:
            versions.append({'version': 'v' + str(version), 'date': '2026-10-02T12:00:00+00:00'})
        locator = {'snapshot_asset_id': self.sid, 'archive_sha256': 'a' * 64,
                   'member': self.manifest['member_name'], 'line_number': number,
                   'raw_record_sha256': 'b' * 64, 'member_byte_offset': number * 2000, 'raw_record_bytes': 2000}
        for item in versions:
            item.update(source_url=self.manifest['source_url'],
                        locator=dict(locator, field='versions.created', version=item['version']))
        return {'kind': 'paper', 'url': url, 'title': 'SYNTHETIC TEST bulk metadata ' + str(number),
                'candidate_key': 'arxiv:' + aid,
                'metadata': {'arxiv_id': aid + 'v' + str(version), 'metadata_source': bulk_l1.SOURCE,
                             'snapshot_asset_id': self.sid, 'archive_sha256': 'a' * 64,
                             'source_url': self.manifest['source_url'],
                             'metadata_locator': locator,
                             'first_submitted_at': first, 'version_history': versions,
                             'abstract': 'SYNTHETIC TEST deterministic evidence only.',
                             'categories': ['cs.RO', 'cs.LG'],
                             'authors': [{'name': 'SYNTHETIC TEST Author', 'affiliation': 'SYNTHETIC TEST'}]}}

    def task(self, candidates):
        content = b''.join(json.dumps(c, sort_keys=True).encode() + b'\n' for c in candidates)
        path = self.root / (uuid.uuid4().hex + '.jsonl.gz')
        with path.open('xb') as output:
            output.write(gzip.compress(content, mtime=0))
        payload = {'snapshot_id': self.sid, 'archive_sha256': 'a' * 64, 'candidate_path': str(path),
                   'candidate_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                   'candidate_content_sha256': hashlib.sha256(content).hexdigest(),
                   'candidate_count': len(candidates), 'candidate_format': bulk_l1.FORMAT,
                   'job_id': self.job['id'], 'coverage': {'synthetic': True}}
        with store.connection() as conn:
            tid = history.enqueue(conn, 'normalization', 'bulk_metadata_page', 'synthetic-bulk:' + uuid.uuid4().hex, payload)
        return store.one('SELECT * FROM pipeline_queue WHERE id=%s', (tid,))

    def indexed(self, candidate):
        return store.one('''SELECT c.*,p.first_submitted_at,p.index_date,p.target_membership,p.relevance,
          p.submission_date_status,p.submission_date_evidence,p.latest_version_at,p.date_lower_bound,p.date_upper_bound
          FROM research_candidates c JOIN paper_index_state p ON p.candidate_id=c.id
          WHERE c.candidate_key=%s''', (candidate['candidate_key'],))

    def test_first_index_and_replay_keep_v1_and_all_metadata_without_author_entities(self):
        candidate = self.candidate()
        task = self.task([candidate])
        bulk_l1.process(task)
        row = self.indexed(candidate)
        self.assertEqual(date(2025, 1, 4), row['first_submitted_at'])
        self.assertEqual(row['first_submitted_at'], row['index_date'])
        self.assertEqual('verified_snapshot_v1_history', row['submission_date_status'])
        self.assertEqual('core_in_scope', row['relevance'])
        self.assertEqual(candidate['metadata']['authors'], row['metadata']['authors'])
        self.assertEqual('a' * 64, row['submission_date_evidence']['archive_sha256'])
        bulk_l1.process(task)  # stale caller cursor must use persisted completed state
        replay = self.task([candidate])
        bulk_l1.process(replay)  # same source in another chunk also deduplicates
        self.assertEqual(1, store.one('SELECT count(*) n FROM candidate_versions WHERE candidate_id=%s', (row['id'],))['n'])
        self.assertEqual(1, store.one('SELECT count(*) n FROM candidate_observations WHERE candidate_id=%s', (row['id'],))['n'])
        self.assertEqual(0, store.one('SELECT count(*) n FROM research_entity_evidence WHERE candidate_id=%s', (row['id'],))['n'])
        self.assertEqual(0, store.one("SELECT count(*) n FROM pipeline_queue WHERE role='fulltext'")['n'])

    def test_older_snapshot_preserves_newer_raw_pointer_and_evidenced_date(self):
        candidate = self.candidate(version=2)
        raw = copy.deepcopy(candidate)
        raw['metadata'].update(arxiv_id=candidate['metadata']['arxiv_id'].replace('v2', 'v5'),
                               oai_metadata_prefix='arXivRaw', metadata_source='arxiv_oai')
        raw['title'] = 'SYNTHETIC TEST newer Raw v5 canonical title'
        saved = ms.save_page(self.job, {'candidates': [raw]})[0]
        store.one('''INSERT INTO paper_index_state(candidate_id,first_submitted_at,index_date,target_membership,relevance,
          normalization_status,policy_version,submission_date_status,submission_date_evidence)
          VALUES(%s,'2025-01-04','2025-01-04','in_target','core_in_scope','normalized','synthetic',
          'verified_v1_history','{"source":"SYNTHETIC Raw v1 evidence"}') RETURNING candidate_id''', (saved['candidate_id'],))
        bulk_l1.process(self.task([candidate]))
        row = self.indexed(candidate)
        self.assertEqual(saved['version_id'], row['current_metadata_version'])
        self.assertEqual(raw['title'], row['title'])
        self.assertEqual('verified_v1_history', row['submission_date_status'])
        self.assertEqual('SYNTHETIC Raw v1 evidence', row['submission_date_evidence']['source'])
        self.assertEqual(2, store.one('SELECT count(*) n FROM candidate_versions WHERE candidate_id=%s', (row['id'],))['n'])

    def test_equal_version_abs_metadata_and_existing_exact_doi_alias_are_preserved(self):
        candidate = self.candidate(version=3)
        original = copy.deepcopy(candidate)
        original['metadata'].update(metadata_source='arxiv_official_abs_history', doi='10.1234/SYNTHETIC')
        original['title'] = 'SYNTHETIC TEST existing official abs canonical title'
        saved = ms.save_page(self.job, {'candidates': [original]})[0]
        venue = ms.save_page(self.job, {'candidates': [{'kind': 'paper', 'url': 'https://example.org/synthetic/' + self.sid,
            'title': 'SYNTHETIC TEST venue', 'metadata': {'doi': '10.1234/SYNTHETIC'}}]})[0]
        alias_id = store.identifier()
        store.one('''INSERT INTO paper_work_aliases(id,alias_candidate_id,canonical_candidate_id,status,rule_version,evidence)
          VALUES(%s,%s,%s,'resolved','synthetic','{"basis":"SYNTHETIC exact DOI"}') RETURNING id''',
                  (alias_id, venue['candidate_id'], saved['candidate_id']))
        before = store.one('SELECT * FROM paper_work_aliases WHERE id=%s', (alias_id,))
        bulk_l1.process(self.task([candidate]))
        self.assertEqual(saved['version_id'], self.indexed(candidate)['current_metadata_version'])
        self.assertEqual(original['title'], self.indexed(candidate)['title'])
        self.assertEqual(before, store.one('SELECT * FROM paper_work_aliases WHERE id=%s', (alias_id,)))

    def test_newer_snapshot_promotes_without_inheriting_old_raw_provenance(self):
        candidate = self.candidate(version=3)
        original = copy.deepcopy(candidate)
        original['metadata'].update(arxiv_id=candidate['metadata']['arxiv_id'].replace('v3', 'v2'),
                                    oai_metadata_prefix='arXivRaw', raw_sha256='c' * 64,
                                    metadata_source='arxiv_oai')
        saved = ms.save_page(self.job, {'candidates': [original]})[0]
        bulk_l1.process(self.task([candidate]))
        row = self.indexed(candidate)
        self.assertNotEqual(saved['version_id'], row['current_metadata_version'])
        self.assertEqual(bulk_l1.SOURCE, row['metadata']['metadata_source'])
        self.assertNotIn('oai_metadata_prefix', row['metadata'])
        self.assertNotIn('raw_sha256', row['metadata'])

    def test_snapshot_corrects_weak_created_date_and_conflict_retains_strong_date(self):
        candidate = self.candidate(first='2025-01-04')
        saved = ms.save_page(self.job, {'candidates': [candidate]})[0]
        store.one('''INSERT INTO paper_index_state(candidate_id,first_submitted_at,index_date,target_membership,relevance,
          normalization_status,policy_version,submission_date_status)
          VALUES(%s,'2026-10-02','2026-10-02','in_target','undetermined','normalized','synthetic',
          'unverified_source_claim') RETURNING candidate_id''', (saved['candidate_id'],))
        bulk_l1.process(self.task([candidate]))
        self.assertEqual(date(2025, 1, 4), self.indexed(candidate)['index_date'])
        disagree = copy.deepcopy(candidate)
        disagree['metadata']['version_history'][0]['date'] = '2025-01-05T12:00:00+00:00'
        bulk_l1.process(self.task([disagree]))
        row = self.indexed(candidate)
        self.assertEqual(date(2025, 1, 4), row['first_submitted_at'])
        self.assertEqual('date_conflict_needs_review', row['submission_date_status'])
        self.assertEqual('2025-01-05', row['submission_date_evidence']['incoming_date'])
        evidence = row['submission_date_evidence']
        bulk_l1.process(self.task([disagree]))
        self.assertEqual(evidence, self.indexed(candidate)['submission_date_evidence'])

    def test_atomic_failure_retains_cursor_without_partial_rows_and_retry_succeeds(self):
        candidates = [self.candidate(1), self.candidate(2)]
        task = self.task(candidates)
        with patch.object(bulk_l1, '_finish_task', side_effect=RuntimeError('SYNTHETIC crash before cursor commit')):
            with self.assertRaisesRegex(RuntimeError, 'SYNTHETIC crash'):
                bulk_l1.process(task)
        self.assertIsNone(store.one('SELECT id FROM research_candidates WHERE candidate_key=%s', (candidates[0]['candidate_key'],)))
        self.assertEqual({}, store.one('SELECT cursor FROM pipeline_queue WHERE id=%s', (task['id'],))['cursor'])
        self.assertEqual(0, store.one("SELECT count(*) n FROM pipeline_queue WHERE identity_key=%s", ('bulk-taxonomy:' + task['id'],))['n'])
        bulk_l1.process(task)
        self.assertEqual(2, store.one('SELECT cursor FROM pipeline_queue WHERE id=%s', (task['id'],))['cursor']['offset'])

    def test_initial_pointer_is_invisible_until_its_source_version_commits_and_failure_rolls_back(self):
        candidate = self.candidate()
        task = self.task([candidate])
        original_connection = store.connection
        checked = []

        class InterruptVersionInsert:
            def __init__(self, conn):
                self.conn = conn

            def __getattr__(self, name):
                return getattr(self.conn, name)

            def execute(self, query, params=(), **kwargs):
                if str(query).startswith('INSERT INTO candidate_versions'):
                    # Another PostgreSQL connection must never see a pointer
                    # whose target source version has not been inserted yet.
                    with original_connection() as independent:
                        external = independent.execute('SELECT current_metadata_version FROM research_candidates WHERE candidate_key=%s',
                                                       (candidate['candidate_key'],)).fetchone()
                    checked.append(external)
                    raise RuntimeError('SYNTHETIC crash before source version insert')
                return self.conn.execute(query, params, **kwargs)

        @contextmanager
        def interrupted_connection():
            with original_connection() as conn:
                yield InterruptVersionInsert(conn)

        with patch.object(store, 'connection', interrupted_connection):
            with self.assertRaisesRegex(RuntimeError, 'before source version insert'):
                bulk_l1.process(task)
        self.assertEqual([None], checked)
        self.assertIsNone(store.one('SELECT id FROM research_candidates WHERE candidate_key=%s', (candidate['candidate_key'],)))
        self.assertEqual({}, store.one('SELECT cursor FROM pipeline_queue WHERE id=%s', (task['id'],))['cursor'])
        bulk_l1.process(task)
        row = self.indexed(candidate)
        target = store.one('SELECT * FROM candidate_versions WHERE id=%s', (row['current_metadata_version'],))
        self.assertEqual(row['id'], target['candidate_id'])
        self.assertEqual(candidate['metadata'], target['metadata'])

    def test_concurrent_first_index_pages_share_one_valid_current_source_version(self):
        candidate = self.candidate()
        tasks = [self.task([candidate]), self.task([candidate])]
        barrier = threading.Barrier(2)

        def ingest(task):
            barrier.wait(timeout=5)
            return bulk_l1.process(task)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(ingest, task) for task in tasks]
            for future in futures:
                self.assertEqual(1, future.result(timeout=15)['offset'])
        row = self.indexed(candidate)
        versions = store.rows('SELECT * FROM candidate_versions WHERE candidate_id=%s', (row['id'],))
        self.assertEqual(1, len(versions))
        self.assertEqual(versions[0]['id'], row['current_metadata_version'])
        self.assertEqual(candidate['metadata'], versions[0]['metadata'])
        self.assertEqual(1, store.one('SELECT count(*) n FROM candidate_observations WHERE candidate_id=%s', (row['id'],))['n'])
        for task in tasks:
            self.assertEqual('completed', store.one('SELECT state FROM pipeline_queue WHERE id=%s', (task['id'],))['state'])

    def test_batches_read_persisted_cursor_and_advance_only_committed_records(self):
        task = self.task([self.candidate(1), self.candidate(2)])
        with patch.dict(os.environ, {'RT_BULK_L1_BATCH_SIZE': '1'}):
            bulk_l1.process(task)
            live = store.one('SELECT * FROM pipeline_queue WHERE id=%s', (task['id'],))
            self.assertEqual(('queued', 1), (live['state'], live['cursor']['offset']))
            bulk_l1.process(task)
        live = store.one('SELECT * FROM pipeline_queue WHERE id=%s', (task['id'],))
        self.assertEqual(('completed', 2), (live['state'], live['cursor']['offset']))

    def test_unverified_or_incomplete_receipts_cannot_be_trusted_via_metadata_flag(self):
        candidate = self.candidate()
        candidate['metadata']['first_submission_status'] = 'verified_snapshot_v1_history'
        task = self.task([candidate])
        for field, value in [('state', 'downloading'), ('verified_at', None), ('member_crc32', None), ('archive_bytes', 1)]:
            with store.connection() as conn:
                conn.execute('UPDATE bulk_snapshot_assets SET state=\'verified\',verified_at=now(),member_crc32=123,archive_bytes=123 WHERE id=%s', (self.sid,))
                conn.execute('UPDATE bulk_snapshot_assets SET ' + field + '=%s WHERE id=%s', (value, self.sid))
            with self.assertRaisesRegex(ValueError, 'integrity receipt'):
                bulk_l1.process(task)
        self.assertIsNone(self.indexed(candidate))

    def test_tampered_chunk_and_source_locator_fail_before_cursor_or_l1_changes(self):
        candidate = self.candidate()
        task = self.task([candidate])
        with Path(task['payload']['candidate_path']).open('ab') as output:
            output.write(b'SYNTHETIC corruption')
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            bulk_l1.process(task)
        bad = copy.deepcopy(candidate)
        bad['metadata']['metadata_locator']['member'] = 'wrong-member.jsonl'
        with self.assertRaisesRegex(ValueError, 'locator'):
            bulk_l1.process(self.task([bad]))
        self.assertIsNone(self.indexed(candidate))

    def test_path_escape_is_rejected_even_with_correct_hashes(self):
        task = self.task([self.candidate()])
        with patch.dict(os.environ, {'RT_BULK_DIR': str(self.root / 'other-trusted-directory')}):
            with self.assertRaisesRegex(ValueError, 'trusted bulk directory'):
                bulk_l1.process(task)
        self.assertEqual({}, store.one('SELECT cursor FROM pipeline_queue WHERE id=%s', (task['id'],))['cursor'])

    def test_scanner_converter_shape_passes_l1_without_losing_source_structured_authors(self):
        from rt_agent.bulk_snapshot_scan import convert_record
        candidate = self.candidate()
        record = {'id': candidate['candidate_key'][6:], 'title': 'SYNTHETIC TEST actual converter contract',
                  'authors': 'SYNTHETIC Author', 'authors_parsed': [['Author', 'SYNTHETIC', '']],
                  'categories': 'cs.RO cs.AI', 'abstract': 'SYNTHETIC TEST original metadata.',
                  'versions': [{'version': 'v1', 'created': 'Sat, 04 Jan 2025 12:00:00 GMT'},
                               {'version': 'v3', 'created': 'Fri, 02 Oct 2026 12:00:00 GMT'}]}
        asset = store.one('SELECT * FROM bulk_snapshot_assets WHERE id=%s', (self.sid,))
        converted = convert_record(record, asset, 1234, 4321, 'd' * 64, 999)
        bulk_l1.process(self.task([converted]))
        row = self.indexed(converted)
        self.assertEqual(date(2025, 1, 4), row['index_date'])
        self.assertEqual(['Author', 'SYNTHETIC', ''], row['metadata']['authors'][0]['source_components'])
        self.assertEqual(1234, row['submission_date_evidence']['locator']['line_number'])

    def test_cross_science_without_keywords_and_unknown_v1_are_retained(self):
        candidate = self.candidate()
        candidate['metadata'].update(categories=['cond-mat.soft'], version_history=[])
        bulk_l1.process(self.task([candidate]))
        row = self.indexed(candidate)
        self.assertEqual('undetermined', row['relevance'])
        self.assertIsNone(row['first_submitted_at'])
        self.assertEqual('unknown_date', row['submission_date_status'])
        self.assertEqual('unknown_date', row['target_membership'])

    def test_taxonomy_reads_committed_source_and_never_queues_fulltext(self):
        candidate = self.candidate()
        candidate['metadata']['abstract'] = 'SYNTHETIC TEST multi-agent orchestration and tool use.'
        task = self.task([candidate])
        bulk_l1.process(task)
        downstream = store.one('SELECT * FROM pipeline_queue WHERE identity_key=%s', ('bulk-taxonomy:' + task['id'],))
        bulk_l1.process_taxonomy(downstream)
        row = self.indexed(candidate)
        self.assertGreater(store.one('SELECT count(*) n FROM paper_topics WHERE candidate_id=%s', (row['id'],))['n'], 0)
        self.assertEqual('verified_snapshot_v1_history', row['submission_date_status'])
        self.assertEqual(0, store.one("SELECT count(*) n FROM pipeline_queue WHERE role='fulltext'")['n'])

    def test_taxonomy_can_wait_for_low_id_without_locking_high_id_in_reverse_order(self):
        # Source order is deliberately opposite to normalized candidate UUID
        # order. A competing normalizer owns low before requesting high.
        # Taxonomy must wait for low without first taking high, which would
        # create a real two-transaction deadlock on overlapping paper batches.
        first, second = self.candidate(1), self.candidate(2)
        high_id, low_id = 'f' + uuid.uuid4().hex, '0' + uuid.uuid4().hex
        for candidate, cid in ((first, high_id), (second, low_id)):
            store.one('''INSERT INTO research_candidates(id,candidate_key,kind,canonical_url,title,metadata)
              VALUES(%s,%s,'paper',%s,%s,%s) RETURNING id''',
                      (cid, candidate['candidate_key'], candidate['url'], candidate['title'], Jsonb(candidate['metadata'])))
        task = self.task([first, second])
        bulk_l1.process(task)
        downstream = store.one('SELECT * FROM pipeline_queue WHERE identity_key=%s', ('bulk-taxonomy:' + task['id'],))
        waiting_for_low = threading.Event()
        original_connection = store.connection

        class ObserveIndexAttempt:
            def __init__(self, conn):
                self.conn = conn

            def __getattr__(self, name):
                return getattr(self.conn, name)

            def execute(self, query, params=(), **kwargs):
                if 'UPDATE paper_index_state SET' in str(query) and params and params[-1] == low_id:
                    waiting_for_low.set()
                return self.conn.execute(query, params, **kwargs)

        @contextmanager
        def observed_connection():
            with original_connection() as conn:
                if threading.current_thread().name.startswith('SYNTHETIC-taxonomy-lock'):
                    yield ObserveIndexAttempt(conn)
                else:
                    yield conn

        with ThreadPoolExecutor(max_workers=1, thread_name_prefix='SYNTHETIC-taxonomy-lock') as pool:
            with original_connection() as competing:
                competing.execute('SELECT candidate_id FROM paper_index_state WHERE candidate_id=%s FOR UPDATE', (low_id,))
                with patch.object(store, 'connection', observed_connection):
                    future = pool.submit(bulk_l1.process_taxonomy, downstream)
                    self.assertTrue(waiting_for_low.wait(timeout=5), 'Taxonomy did not reach its overlapping L1 row')
                    # NOWAIT is a behavioral assertion: the overlapping
                    # taxonomy transaction must not already own this row.
                    competing.execute('SELECT candidate_id FROM paper_index_state WHERE candidate_id=%s FOR UPDATE NOWAIT', (high_id,))
            future.result(timeout=10)
        self.assertEqual('completed', store.one('SELECT state FROM pipeline_queue WHERE id=%s', (downstream['id'],))['state'])

    def test_copy_batch_throughput_and_dedupe_of_1000_metadata_records(self):
        from rt_agent.bulk_snapshot_scan import convert_record
        asset = store.one('SELECT * FROM bulk_snapshot_assets WHERE id=%s', (self.sid,))
        candidates = []
        for number in range(1, 1001):
            base = self.candidate(number)
            record = {'id': base['candidate_key'][6:], 'title': base['title'],
                      'authors': 'SYNTHETIC TEST twelve structured authors',
                      'authors_parsed': [['SyntheticName' + str(i), 'Test', ''] for i in range(12)],
                      'categories': 'cs.RO cs.LG',
                      'abstract': 'SYNTHETIC TEST source-shaped metadata evidence. ' * 30,
                      'versions': [{'version': 'v1', 'created': 'Sat, 04 Jan 2025 12:00:00 GMT'},
                                   {'version': 'v3', 'created': 'Fri, 02 Oct 2026 12:00:00 GMT'}]}
            candidates.append(convert_record(record, asset, number, number * 2000, 'd' * 64, 2000))
        task = self.task(candidates)
        started = time.monotonic()
        result = bulk_l1.process(task)
        elapsed = time.monotonic() - started
        self.assertEqual(1000, result['offset'])
        count = store.one('SELECT count(*) n FROM candidate_observations WHERE job_id=%s', (self.job['id'],))['n']
        self.assertEqual(1000, count)
        print('SYNTHETIC COPY benchmark: 1000 source-shaped records (%d JSON bytes/record) in %.3fs (%.1f records/s)'
              % (len(json.dumps(candidates[0])), elapsed, 1000 / elapsed))
