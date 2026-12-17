"""The maintenance plan uses retained synthetic PostgreSQL data, never sources."""
import copy
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(ROOT), str(ROOT / 'tests')]
from psycopg.types.json import Jsonb
from test_store import IsolatedPostgresTest
from rt_agent import history, monitor_store as ms, normalization, store
from scripts import reclassify_oai_created_claims as repair


class OaiCreatedClaimXmlTests(unittest.TestCase):
    def xml(self, identifier='9912.00001', created='2025-01-02', namespace='http://arxiv.org/OAI/arXiv/'):
        return '<record><arXiv xmlns="' + namespace + '"><id>' + identifier + '</id><created>' + created + '</created></arXiv></record>'

    def test_legacy_xml_requires_native_namespace_identity_and_one_valid_created(self):
        metadata = {'raw_metadata_xml': self.xml()}
        created, proof = repair.created_claim(metadata, 'arxiv:9912.00001')
        self.assertEqual(date(2025, 1, 2), created)
        self.assertEqual('retained_original_arxiv_metadata_xml', proof['basis'])
        self.assertEqual(hashlib.sha256(metadata['raw_metadata_xml'].encode()).hexdigest(), proof['raw_metadata_xml_sha256'])
        bad = [self.xml(identifier='9912.00002'), self.xml(identifier='arxiv:9912.00001'),
               self.xml(identifier='9912.00001v2'), self.xml(namespace='https://example.org/SYNTHETIC'),
               self.xml(created='not a date'), self.xml().replace('<created>2025-01-02</created>', ''),
               self.xml().replace('</arXiv>', '<created>2025-01-02</created></arXiv>'),
               '<record>' + self.xml() + self.xml() + '</record>', '<broken>', 'x' * 2_000_001,
               '<!DOCTYPE x [<!ENTITY fake "2025-01-02">]><arXiv xmlns="http://arxiv.org/OAI/arXiv/"><id>9912.00001</id><created>&fake;</created></arXiv>']
        for raw in bad:
            with self.subTest(raw=raw[:100]):
                self.assertIsNone(repair.created_claim({'raw_metadata_xml': raw}, 'arxiv:9912.00001')[0])
        self.assertIsNone(repair.created_claim({'first_submitted_at': '2025-01-02'}, 'arxiv:9912.00001')[0])


class OaiCreatedReclassificationTests(IsolatedPostgresTest):
    serial = 0
    paper_serial = 0

    def setUp(self):
        type(self).serial += 1
        self.day = str(date(2025, 1, 1) + timedelta(days=type(self).serial))
        self.folder = tempfile.TemporaryDirectory(prefix='synthetic-oai-created-')
        self.addCleanup(self.folder.cleanup)

    def paper(self):
        type(self).paper_serial += 1
        identifier = '9912.' + str(type(self).paper_serial).zfill(5)
        return {'kind': 'paper', 'url': 'https://arxiv.org/abs/' + identifier,
          'title': 'SYNTHETIC created-only source, no scientific claim',
          'metadata': {'synthetic': True, 'arxiv_id': identifier, 'canonical_arxiv_id': identifier,
            'metadata_source': 'arxiv_official_oai_pmh', 'oai_metadata_prefix': 'arXiv',
            'first_submitted_at': self.day, 'source_created_at': self.day,
            'first_submission_status': 'unverified_source_claim', 'version_history': [],
            'categories': ['cs.AI'], 'authors': [], 'abstract': 'SYNTHETIC TEST',
            'source_url': 'https://oaipmh.arxiv.org/oai?verb=ListRecords&SYNTHETIC=1',
            'raw_sha256': 'a' * 64, 'raw_path': 'SYNTHETIC retained original source',
            'metadata_locator': {'type': 'oai_metadata', 'record_index': 3, 'metadata_prefix': 'arXiv'}}}

    def seed(self, candidates):
        job = self.new_job()
        saved = ms.save_page(job, {'candidates': candidates, 'coverage': {'synthetic': True}})
        with store.connection() as conn:
            for item in saved:
                conn.execute('''INSERT INTO paper_index_state(candidate_id,first_submitted_at,index_date,
                  target_membership,relevance,normalization_status,submission_date_status,submission_date_evidence,
                  date_basis,date_precision,date_lower_bound,date_upper_bound,policy_version)
                  VALUES(%s,%s,%s,'in_target','core_in_scope','normalized','unverified_source_claim',%s,
                    'arxiv_first_submission','day',%s,%s,'SYNTHETIC old date policy')''',
                    (item['candidate_id'], self.day, self.day, Jsonb({'source_url': item['candidate']['metadata']['source_url'],
                      'basis': 'source_date_claim_not_independently_verified'}), self.day, self.day))
        return saved

    def run_plan(self, apply=False):
        return repair.reclassify(apply=apply, output_dir=self.folder.name, start_date=self.day, end_date=self.day)

    def state(self, identifier):
        return store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s', (identifier,))

    def counts(self):
        return store.one('''SELECT (SELECT count(*) FROM research_jobs) jobs,
          (SELECT count(*) FROM pipeline_queue) queue,(SELECT count(*) FROM candidate_versions) versions,
          (SELECT count(*) FROM candidate_observations) observations''')

    def test_dry_run_is_precise_and_never_changes_index_or_source_rows(self):
        candidates = [self.paper() for _ in range(8)]
        candidates[1]['metadata'].update(metadata_source='arxiv_official_api', discovery='arxiv_official_api')
        candidates[2]['metadata']['oai_metadata_prefix'] = 'arXivRaw'
        candidates[3]['metadata']['version_history'] = [{'version': 'v1', 'date': self.day}]
        candidates[4]['metadata']['source_created_at'] = '2020-01-01'
        saved = self.seed(candidates)
        for index, status in ((5, 'verified_v1_history'), (6, 'date_conflict_needs_review')):
            store.one('UPDATE paper_index_state SET submission_date_status=%s WHERE candidate_id=%s RETURNING candidate_id',
                      (status, saved[index]['candidate_id']))
        # A merge retaining old OAI flags cannot override a current API source.
        api_version = copy.deepcopy(candidates[7]['metadata'])
        api_version.update(metadata_source='arxiv_official_api', discovery='arxiv_official_api')
        store.one('UPDATE candidate_versions SET metadata=%s WHERE id=%s RETURNING id',
                  (Jsonb(api_version), saved[7]['version_id']))
        before = self.counts(); indexed = [self.state(item['candidate_id']) for item in saved]
        result = self.run_plan()
        self.assertEqual(1, result['selected_count'])
        self.assertEqual(saved[0]['candidate_id'], result['selected'][0]['candidate_id'])
        self.assertTrue(result['dry_run']); self.assertFalse(result['applied'])
        self.assertNotIn('backup', result)
        self.assertEqual(before, self.counts())
        self.assertEqual(indexed, [self.state(item['candidate_id']) for item in saved])
        self.assertEqual('confirmed_structured_created_only', repair.eligibility({
          'candidate': store.one('SELECT * FROM research_candidates WHERE id=%s', (saved[0]['candidate_id'],)),
          'current_version': store.one('SELECT * FROM candidate_versions WHERE id=%s', (saved[0]['version_id'],)),
          'index_state': indexed[0]})[1])
        raw = Path(result['proof']['path']).read_bytes()
        self.assertEqual(result['proof']['sha256'], hashlib.sha256(raw).hexdigest())

    def test_apply_backs_up_before_enqueue_preserves_metadata_and_batches_fifty(self):
        candidates = [self.paper() for _ in range(53)]
        saved = self.seed(candidates)
        original_states = {item['candidate_id']: self.state(item['candidate_id']) for item in saved}
        original_candidates = {item['candidate_id']: store.one('SELECT * FROM research_candidates WHERE id=%s', (item['candidate_id'],)) for item in saved}
        original_enqueue = history.enqueue

        def observe_backup(conn, role, kind, key, payload):
            backup = payload['coverage']['backup']; raw = Path(backup['path']).read_bytes()
            self.assertEqual(backup['sha256'], hashlib.sha256(raw).hexdigest())
            content = json.loads(raw)
            self.assertEqual(53, len(content['rows']))
            self.assertEqual(53, len(content['current_version_observations']))
            self.assertTrue(all(row['index_state']['submission_date_status'] == 'unverified_source_claim' for row in content['rows']))
            return original_enqueue(conn, role, kind, key, payload)

        with patch.object(history, 'enqueue', side_effect=observe_backup):
            result = self.run_plan(apply=True)
        self.assertTrue(result['applied']); self.assertEqual(2, len(result['queue_ids']))
        tasks = store.rows('SELECT * FROM pipeline_queue WHERE id=ANY(%s) ORDER BY id', (result['queue_ids'],))
        self.assertEqual([3, 50], sorted(len(t['payload']['candidates']) for t in tasks))
        source_by_key = {ms.identity(candidate)[0]: candidate for candidate in candidates}
        for task in tasks:
            payload = task['payload']
            self.assertEqual('normalization', task['role']); self.assertEqual('metadata_page', task['kind'])
            self.assertEqual('bulk_bootstrap', payload['priority']); self.assertNotIn('force', payload)
            self.assertEqual(repair.POLICY, payload['reclassification_policy'])
            self.assertEqual(0, payload['coverage']['network_requests'])
            self.assertFalse(payload['coverage']['source_freshness_advanced'])
            self.assertNotIn('fetched_at', payload['coverage'])
            for candidate in payload['candidates']:
                self.assertEqual(source_by_key[ms.identity(candidate)[0]], candidate)
        for item in saved:
            self.assertEqual(original_states[item['candidate_id']], self.state(item['candidate_id']))
            self.assertEqual(original_candidates[item['candidate_id']], store.one('SELECT * FROM research_candidates WHERE id=%s', (item['candidate_id'],)))

    def test_existing_policy_tasks_and_manual_pause_are_never_resumed_on_replay(self):
        saved = self.seed([self.paper() for _ in range(2)])
        first = self.run_plan(apply=True)
        paused = store.one("UPDATE pipeline_queue SET state='paused',error=%s WHERE id=%s RETURNING *",
                           (Jsonb({'code': 'SYNTHETIC manual pause'}), first['queue_ids'][0]))
        before = self.counts()
        replay = self.run_plan(apply=True)
        self.assertEqual(2, replay['selected_count']); self.assertEqual(0, replay['newly_selected_count'])
        self.assertEqual(2, replay['already_enqueued_count']); self.assertEqual([], replay['queue_ids'])
        self.assertFalse(replay['applied']); self.assertEqual(before, self.counts())
        self.assertEqual(paused, store.one('SELECT * FROM pipeline_queue WHERE id=%s', (paused['id'],)))
        # Changing the next selected batch must not enqueue already-covered versions.
        self.seed([self.paper()])
        appended = self.run_plan(apply=True)
        self.assertEqual(1, appended['newly_selected_count'])
        task = store.one('SELECT * FROM pipeline_queue WHERE id=%s', (appended['queue_ids'][0],))
        self.assertEqual(1, len(task['payload']['candidates']))
        self.assertFalse(set(task['payload']['original_current_version_ids']) & {item['version_id'] for item in saved})

    def test_backup_failure_and_mid_enqueue_failure_roll_back_all_database_writes(self):
        self.seed([self.paper() for _ in range(51)])
        before = self.counts()
        with patch.object(repair, 'immutable', side_effect=OSError('SYNTHETIC backup failure')):
            with self.assertRaisesRegex(OSError, 'backup failure'):
                self.run_plan(apply=True)
        self.assertEqual(before, self.counts())
        original = history.enqueue; calls = []

        def fail_after_one(*args, **kwargs):
            calls.append(True)
            if len(calls) == 2:
                raise RuntimeError('SYNTHETIC interrupted queue transaction')
            return original(*args, **kwargs)

        with patch.object(history, 'enqueue', side_effect=fail_after_one):
            with self.assertRaisesRegex(RuntimeError, 'interrupted queue transaction'):
                self.run_plan(apply=True)
        self.assertEqual(2, len(calls)); self.assertEqual(before, self.counts())
        self.assertEqual(1, len(list(Path(self.folder.name).glob('before-oai-created-reclassification-*.json'))))

    def test_normal_page_reclassification_withholds_weak_dates_without_altering_claims(self):
        original = self.paper(); item = self.seed([original])[0]
        result = self.run_plan(apply=True)
        task = store.one('SELECT * FROM pipeline_queue WHERE id=%s', (result['queue_ids'][0],))
        normalization.process(task)
        indexed = self.state(item['candidate_id'])
        for field in ('first_submitted_at', 'index_date', 'date_lower_bound', 'date_upper_bound'):
            self.assertIsNone(indexed[field], field)
        self.assertEqual('unknown_date', indexed['target_membership'])
        self.assertEqual('unverified_source_created_date', indexed['submission_date_status'])
        metadata = store.one('SELECT metadata FROM research_candidates WHERE id=%s', (item['candidate_id'],))['metadata']
        self.assertEqual(original['metadata']['source_created_at'], metadata['source_created_at'])
        self.assertEqual(original['metadata']['first_submitted_at'], metadata['first_submitted_at'])
        self.assertEqual(original['metadata']['raw_sha256'], metadata['raw_sha256'])
        self.assertEqual('completed', store.one('SELECT state FROM pipeline_queue WHERE id=%s', (task['id'],))['state'])

    def test_stronger_v1_arriving_after_enqueue_remains_authoritative(self):
        item = self.seed([self.paper()])[0]
        result = self.run_plan(apply=True)
        proof = {'source_url': 'https://oaipmh.arxiv.org/oai?verb=GetRecord&SYNTHETIC=1',
                 'raw_sha256': 'b' * 64, 'basis': 'explicit_v1_version_history'}
        store.one('''UPDATE paper_index_state SET first_submitted_at='2020-01-01',index_date='2020-01-01',
          date_lower_bound='2020-01-01',date_upper_bound='2020-01-01',target_membership='out_of_target',
          submission_date_status='verified_v1_history',submission_date_evidence=%s WHERE candidate_id=%s RETURNING candidate_id''',
                  (Jsonb(proof), item['candidate_id']))
        normalization.process(store.one('SELECT * FROM pipeline_queue WHERE id=%s', (result['queue_ids'][0],)))
        indexed = self.state(item['candidate_id'])
        self.assertEqual(date(2020, 1, 1), indexed['first_submitted_at'])
        self.assertEqual(date(2020, 1, 1), indexed['index_date'])
        self.assertEqual('verified_v1_history', indexed['submission_date_status'])
        self.assertEqual(proof, indexed['submission_date_evidence'])
        self.assertEqual('out_of_target', indexed['target_membership'])

    def test_apply_refreshes_stronger_evidence_committed_while_acquiring_index_lock(self):
        item = self.seed([self.paper()])[0]
        before = self.counts(); reached_index_phase = threading.Event()
        original = repair._refresh_locked_index_states

        def observed_refresh(conn, rows):
            reached_index_phase.set()
            return original(conn, rows)

        pool = ThreadPoolExecutor(max_workers=1)
        try:
            with store.connection() as blocker:
                blocker.execute('SELECT candidate_id FROM paper_index_state WHERE candidate_id=%s FOR UPDATE', (item['candidate_id'],))
                with patch.object(repair, '_refresh_locked_index_states', side_effect=observed_refresh):
                    future = pool.submit(self.run_plan, True)
                    try:
                        self.assertTrue(reached_index_phase.wait(5), 'Apply did not reach its second, index-lock phase')
                        blocker.execute('''UPDATE paper_index_state SET submission_date_status='verified_v1_history',
                          submission_date_evidence=%s WHERE candidate_id=%s''',
                          (Jsonb({'source_url': 'https://oaipmh.arxiv.org/oai?verb=GetRecord&SYNTHETIC=1'}), item['candidate_id']))
                        blocker.commit()
                    finally:
                        blocker.rollback()
                    result = future.result(timeout=10)
            self.assertEqual(0, result['selected_count'])
            self.assertEqual(1, result['excluded_counts']['strong_or_conflicting_date_preserved'])
            self.assertNotIn('backup', result); self.assertFalse(result['applied'])
            self.assertEqual(before, self.counts())
            self.assertEqual('verified_v1_history', self.state(item['candidate_id'])['submission_date_status'])
        finally:
            pool.shutdown(wait=True)

    def test_legacy_original_xml_and_different_prior_weak_date_are_reclassified(self):
        candidate = self.paper(); identifier = candidate['metadata']['canonical_arxiv_id']
        candidate['metadata'].pop('source_created_at')
        candidate['metadata']['raw_metadata_xml'] = OaiCreatedClaimXmlTests().xml(identifier, self.day)
        item = self.seed([candidate])[0]
        previous_weak = str(date.fromisoformat(self.day) - timedelta(days=1))
        store.one('''UPDATE paper_index_state SET first_submitted_at=%s,index_date=%s,
          date_lower_bound=%s,date_upper_bound=%s WHERE candidate_id=%s RETURNING candidate_id''',
          (previous_weak, previous_weak, previous_weak, previous_weak, item['candidate_id']))
        # Select the old indexed date, while the current native source claim is
        # a different unsupported day. It must not survive through COALESCE.
        result = repair.reclassify(apply=True, output_dir=self.folder.name, start_date=previous_weak, end_date=self.day)
        self.assertEqual(1, result['newly_selected_count'])
        backup = json.loads(Path(result['backup']['path']).read_text('utf-8'))
        self.assertEqual('retained_original_arxiv_metadata_xml', backup['original_created_proofs'][0]['basis'])
        self.assertEqual(previous_weak, backup['rows'][0]['index_state']['first_submitted_at'])
        normalization.process(store.one('SELECT * FROM pipeline_queue WHERE id=%s', (result['queue_ids'][0],)))
        self.assertIsNone(self.state(item['candidate_id'])['first_submitted_at'])

    def test_queue_reuses_exact_source_metadata_and_cannot_make_a_hybrid_version(self):
        candidate = self.paper(); candidate['metadata']['title'] = candidate['title']
        item = self.seed([candidate])[0]
        merged = dict(candidate['metadata'], retained_other_source_value='SYNTHETIC older unrelated source field')
        store.one('UPDATE research_candidates SET metadata=%s,title=%s WHERE id=%s RETURNING id',
                  (Jsonb(merged), 'SYNTHETIC merged title differs from source', item['candidate_id']))
        before_versions = self.counts()['versions']
        result = self.run_plan(apply=True)
        task = store.one('SELECT * FROM pipeline_queue WHERE id=%s', (result['queue_ids'][0],))
        queued = task['payload']['candidates'][0]
        self.assertEqual(candidate['metadata'], queued['metadata'])
        self.assertEqual(candidate['title'], queued['title'])
        self.assertEqual(candidate['url'], queued['url'])
        self.assertNotIn('retained_other_source_value', queued['metadata'])
        normalization.process(task)
        self.assertEqual(before_versions, self.counts()['versions'])
        original = store.one('SELECT metadata FROM candidate_versions WHERE id=%s', (item['version_id'],))['metadata']
        self.assertEqual(candidate['metadata'], original)

