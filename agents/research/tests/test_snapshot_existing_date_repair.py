"""Existing-only date repair with synthetic ZIPs and retained isolated PG schemas.

No public archive or production table is read, no API transport is exercised,
and original snapshot ledgers are compared before/after every repair scenario.
"""
import copy
from datetime import date
import gzip
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import uuid
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(ROOT), str(ROOT / 'tests')]
import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
from tests.test_store import IsolatedPostgresTest
from tests.test_bulk_snapshot_scan import record
from rt_agent import acquisition, bulk_l1, history, monitor_store as ms, store
from rt_agent import snapshot_existing_date_repair as repair


class ExistingSnapshotDateRepairTests(IsolatedPostgresTest):
    def setUp(self):
        # seed() intentionally inventories all weak candidates. A fresh retained
        # schema per case prevents earlier synthetic cases becoming its targets.
        case_schema = 'rt_test_' + uuid.uuid4().hex
        with psycopg.connect(os.environ['RT_DATABASE_URL'], connect_timeout=5) as conn:
            conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(case_schema)))
        self.case_environment = patch.dict(os.environ, {'RT_TEST_SCHEMA': case_schema})
        self.case_environment.start(); self.addCleanup(self.case_environment.stop)
        store.migrate()
        self.directory = tempfile.TemporaryDirectory(prefix='rt-existing-date-repair-synthetic-')
        self.addCleanup(self.directory.cleanup)
        self.root_environment = patch.dict(os.environ, {'RT_BULK_SNAPSHOT_DIR': self.directory.name,
            'RT_BULK_DIR': self.directory.name})
        self.root_environment.start(); self.addCleanup(self.root_environment.stop)
        self.addCleanup(repair.close_all)
        seed = int(uuid.uuid4().hex[:8], 16)
        self.ids = ['2001.%05d' % (10000 + (seed + i) % 80000) for i in range(8)]
        self.campaign_id = 'SYNTHETIC-campaign-' + uuid.uuid4().hex

    def make_asset(self, records, batch_lines=2):
        sid = 'SYNTHETIC-existing-' + uuid.uuid4().hex
        member = 'arxiv-metadata-oai-snapshot.json'
        self.raw_lines = [(value if isinstance(value, bytes) else (json.dumps(value) + '\n').encode()) for value in records]
        raw = b''.join(self.raw_lines)
        path = Path(self.directory.name) / (sid + '.zip')
        with zipfile.ZipFile(path, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(member, raw)
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo(member)
        manifest = {'dataset': 'Cornell-University/arxiv', 'dataset_version': 310,
            'source_url': 'https://www.kaggle.com/datasets/Cornell-University/arxiv/versions/310',
            'member_name': member, 'expected_archive_bytes': path.stat().st_size,
            'expected_member_bytes': len(raw), 'metadata_updated_at': '2026-10-31T23:52:22.713Z',
            'target_categories': ['cs.AI'], 'target_start': '2024-11-03', 'target_end': '2026-11-02',
            'synthetic': True}
        asset = store.one('''INSERT INTO bulk_snapshot_assets(id,source_manifest,archive_path,partial_path,
            archive_sha256,archive_bytes,downloaded_bytes,member_name,member_uncompressed_bytes,
            member_crc32,state,verified_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'verified',now()) RETURNING *''',
            (sid, Jsonb(manifest), str(path), str(path) + '.part', hashlib.sha256(path.read_bytes()).hexdigest(),
             path.stat().st_size, path.stat().st_size, member, len(raw), info.CRC))
        store.one('''INSERT INTO historical_campaigns(id,identity_key,target_start,target_end,harvest_cutoff,
            earliest_datestamp,config,discovery) VALUES(%s,%s,'2024-11-03','2026-11-02','2026-11-03',
            '2007-01-01',%s,'{"synthetic":true}') RETURNING id''',
            (self.campaign_id, self.campaign_id, Jsonb({'preferred_metadata_prefix': 'arXivRaw',
                'bulk_bootstrap_asset': sid, 'core': ['cs.AI'], 'cross': [], 'science': []})))
        # A frozen original-scan ledger exists separately from the new task.
        with store.connection() as conn:
            original_scan = history.enqueue(conn, 'historical', 'bulk_snapshot_scan', 'SYNTHETIC-original:' + sid,
                {'snapshot_id': sid, 'synthetic': True})
            conn.execute("UPDATE pipeline_queue SET state='completed' WHERE id=%s", (original_scan,))
            conn.execute('''INSERT INTO bulk_snapshot_scans(id,snapshot_id,line_number,batch_count,total_records,
                matched_records,state,cursor) VALUES(%s,%s,7,2,7,1,'completed',%s)''',
                (original_scan, sid, Jsonb({'SYNTHETIC_original_selected_scope': True})))
            conn.execute('''INSERT INTO bulk_snapshot_record_ids(snapshot_id,arxiv_id,first_line)
                VALUES(%s,'2501.99999',7)''', (sid,))
        self.asset = asset
        self.original_ledger = self.ledger()
        self.batch_lines = batch_lines
        return asset

    def ledger(self):
        return {'ids': store.rows('SELECT * FROM bulk_snapshot_record_ids ORDER BY snapshot_id,arxiv_id'),
            'scans': store.rows('SELECT * FROM bulk_snapshot_scans ORDER BY id')}

    def existing(self, aid, claim='2026-10-15', status='unverified_source_claim', normalized=True,
                 membership='in_target', kind='paper', key=None):
        key = key or 'arxiv:' + aid
        cid, vid = store.identifier(), store.identifier()
        meta = {'arxiv_id': aid + 'v2', 'canonical_arxiv_id': aid, 'categories': ['cs.AI'],
            'metadata_source': 'arxiv_official_oai_pmh', 'oai_metadata_prefix': 'arXiv',
            'first_submitted_at': claim, 'version_at': '2026-10-15T12:00:00Z',
            'source_url': 'https://oaipmh.arxiv.org/oai?SYNTHETIC',
            'raw_metadata_xml': '<SYNTHETIC retained-source-created>' + claim + '</SYNTHETIC retained-source-created>'}
        source_url = 'https://arxiv.org/abs/' + aid + 'v2'
        non_arxiv = not key.startswith('arxiv:')
        if non_arxiv:
            source_url = 'https://proceedings.mlr.press/v1/SYNTHETIC.html'
            meta = {'metadata_source': 'pmlr', 'publication_date': claim, 'publication_date_precision': 'day',
                'source_url': source_url, 'categories': ['SYNTHETIC-publication'], 'synthetic': True}
        with store.connection() as conn:
            conn.execute('''INSERT INTO research_candidates(id,candidate_key,kind,canonical_url,title,metadata)
                VALUES(%s,%s,%s,%s,'SYNTHETIC existing weak date',%s)''',
                (cid, key, kind, source_url, Jsonb(meta)))
            conn.execute('''INSERT INTO candidate_versions(id,candidate_id,version_label,metadata_hash,metadata,source_url)
                VALUES(%s,%s,'v2',%s,%s,%s)''',
                (vid, cid, ms.digest(meta), Jsonb(meta), source_url))
            conn.execute('UPDATE research_candidates SET current_metadata_version=%s WHERE id=%s', (vid, cid))
            if normalized:
                conn.execute('''INSERT INTO paper_index_state(candidate_id,first_submitted_at,target_membership,
                    relevance,normalization_status,policy_version,index_date,date_basis,date_precision,
                    submission_date_status,submission_date_evidence,date_lower_bound,date_upper_bound)
                    VALUES(%s,%s,%s,'core_in_scope','normalized','SYNTHETIC-old-date-policy',%s,
                    'arxiv_first_submission','day',%s,%s,%s,%s)''',
                    (cid, claim, membership, claim, status,
                     Jsonb({'source_url': meta['source_url'], 'SYNTHETIC_old_date_claim': claim}), claim, claim))
        return {'candidate_id': cid, 'version_id': vid, 'candidate_key': key, 'metadata': meta}

    def seeded(self):
        result = repair.seed(self.asset['id'], self.campaign_id, apply=True)
        task = store.one('SELECT * FROM pipeline_queue WHERE id=%s', (result['task_id'],))
        payload = dict(task['payload'], batch_lines=self.batch_lines)
        store.one('UPDATE pipeline_queue SET payload=%s WHERE id=%s RETURNING id', (Jsonb(payload), task['id']))
        return result, self.live(task)

    def live(self, task):
        return store.one('SELECT * FROM pipeline_queue WHERE id=%s', (task['id'],))

    def children(self, task, kind='bulk_metadata_page'):
        return store.rows('''SELECT * FROM pipeline_queue WHERE kind=%s AND payload->>'job_id'=%s
            ORDER BY created_at,id''', (kind, task['payload']['job_id']))

    def packets(self, task):
        values = []
        for child in self.children(task):
            payload = child['payload']; compressed = Path(payload['candidate_path']).read_bytes()
            self.assertEqual(payload['candidate_sha256'], hashlib.sha256(compressed).hexdigest())
            raw = gzip.decompress(compressed)
            self.assertEqual(payload['candidate_content_sha256'], hashlib.sha256(raw).hexdigest())
            batch = [json.loads(line) for line in raw.splitlines()]
            self.assertEqual(payload['candidate_count'], len(batch))
            self.assertEqual(len(batch), len({row['candidate_key'] for row in batch}))
            self.assertNotIn('candidates', payload)
            values.extend(batch)
        return values

    def advance(self, task, normalize=False, until=None):
        for _ in range(30):
            live = self.live(task)
            if live['state'] in ('completed', 'completed_with_gaps') or (until and live['cursor'].get('phase') == until):
                return live
            repair.process(live)
            if normalize:
                for child in self.children(task):
                    if child['state'] not in ('completed', 'completed_with_gaps'):
                        bulk_l1.process(child)
        self.fail('Synthetic existing-date repair did not reach the requested terminal/phase')

    def restarted_batch(self, manifest, cursor=None, limit=100, **caps):
        cursor = cursor or {}
        reader = repair._Reader(self.asset, cursor)
        try:
            batch = repair._batch(reader, self.asset, manifest, limit, **caps)
            checkpoint = {'line_number': reader.line_number, 'member_byte_offset': reader.offset,
                'last_record': batch['last_record'] or cursor.get('last_record')}
        finally:
            reader.close()
        return batch, checkpoint

    def assert_source_receipts(self, candidates):
        native = {}
        offset = 0
        for line_number, raw in enumerate(self.raw_lines, 1):
            native[json.loads(raw)['id']] = (line_number, offset, raw)
            offset += len(raw)
        for candidate in candidates:
            meta = candidate['metadata']; locator = meta['metadata_locator']
            line, offset, raw = native[meta['canonical_arxiv_id']]
            self.assertEqual(line, locator['line_number'])
            self.assertEqual(offset, locator['member_byte_offset'])
            self.assertEqual(len(raw), locator['raw_record_bytes'])
            self.assertEqual(hashlib.sha256(raw).hexdigest(), locator['raw_record_sha256'])
            self.assertEqual(raw, Path(meta['snapshot_raw_record_path']).read_bytes())

    def test_seed_is_dry_by_default_and_freezes_only_existing_weak_target_arxiv(self):
        self.make_asset([record(self.ids[0])])
        weak = self.existing(self.ids[0]); unnormalized = self.existing(self.ids[1], normalized=False)
        self.existing(self.ids[2], status='verified_v1_history')
        self.existing(self.ids[3], claim='2020-01-01', membership='out_of_target')
        self.existing(self.ids[4], key='url:SYNTHETIC-PMLR')
        before_tasks = store.one('SELECT count(*) n FROM pipeline_queue')['n']
        before_jobs = store.one('SELECT count(*) n FROM research_jobs')['n']
        dry = repair.seed(self.asset['id'], self.campaign_id)
        self.assertEqual(before_tasks, store.one('SELECT count(*) n FROM pipeline_queue')['n'])
        self.assertEqual(before_jobs, store.one('SELECT count(*) n FROM research_jobs')['n'])
        self.assertEqual({weak['candidate_key'], unnormalized['candidate_key']},
            {row['candidate_key'] for row in dry['manifest']['targets']})
        frozen = next(row for row in dry['manifest']['targets'] if row['candidate_key'] == weak['candidate_key'])
        self.assertEqual({'source_url': weak['metadata']['source_url'], 'SYNTHETIC_old_date_claim': '2026-10-15'},
            frozen['original_index_state']['submission_date_evidence'])
        self.assertEqual('2026-10-15', frozen['original_index_state']['first_submitted_at'])
        first = repair.seed(self.asset['id'], self.campaign_id, apply=True)
        second = repair.seed(self.asset['id'], self.campaign_id, apply=True)
        self.assertEqual(first['task_id'], second['task_id'])
        self.assertEqual(first['manifest_sha256'], second['manifest_sha256'])
        self.assertEqual(self.original_ledger, self.ledger())

    def test_native_v1_outside_window_is_kept_and_only_existing_rows_are_repaired(self):
        old = record(self.ids[0], categories='math.AG', versions=[
            {'version': 'v1', 'created': 'Tue, 31 Dec 2019 23:30:00 GMT'},
            {'version': 'v2', 'created': 'Thu, 15 Oct 2026 12:00:00 GMT'}])
        self.make_asset([record('2501.90001'), old])
        original = self.existing(self.ids[0]); result, task = self.seeded()
        final = self.advance(task, normalize=True)
        self.assertEqual('completed', final['state'])
        self.assertEqual(1, store.one('SELECT count(*) n FROM research_candidates')['n'])
        row = store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s', (original['candidate_id'],))
        self.assertEqual(date(2019, 12, 31), row['first_submitted_at'])
        self.assertEqual('out_of_target', row['target_membership'])
        self.assertEqual('verified_snapshot_v1_history', row['submission_date_status'])
        packet = self.packets(task)
        self.assertEqual([original['candidate_key']], [item['candidate_key'] for item in packet])
        proof = packet[0]['metadata']['metadata_locator']
        self.assertEqual(2, proof['line_number']); self.assertEqual(len(self.raw_lines[0]), proof['member_byte_offset'])
        self.assertEqual(hashlib.sha256(self.raw_lines[1]).hexdigest(), proof['raw_record_sha256'])
        self.assertEqual(len(self.raw_lines[1]), proof['raw_record_bytes'])
        cached_raw = Path(packet[0]['metadata']['snapshot_raw_record_path'])
        self.assertTrue(cached_raw.is_relative_to(Path(self.directory.name)))
        self.assertEqual(self.raw_lines[1], cached_raw.read_bytes())
        old_version = store.one('SELECT metadata FROM candidate_versions WHERE id=%s', (original['version_id'],))
        self.assertEqual(original['metadata'], old_version['metadata'])
        self.assertEqual(self.original_ledger, self.ledger())
        self.assertEqual('bulk_bootstrap', self.children(task)[0]['payload']['priority'])

    def test_handoff_interruption_rolls_back_checkpoint_and_resume_is_idempotent(self):
        fixtures = [record('2501.90001'), record(self.ids[0]), record(self.ids[1])]
        self.make_asset(fixtures, batch_lines=2)
        self.existing(self.ids[0]); self.existing(self.ids[1])
        seeded, task = self.seeded(); before = self.live(task)['cursor']
        with patch.object(history, 'enqueue', side_effect=RuntimeError('SYNTHETIC dispatch interrupted')):
            with self.assertRaisesRegex(RuntimeError, 'SYNTHETIC'):
                repair.process(task)
        self.assertEqual(before, self.live(task)['cursor'])
        self.assertEqual([], self.children(task))
        final = self.advance(task, normalize=True)
        self.assertEqual('completed', final['state'])
        packet_count = len(self.children(task)); packet_values = self.packets(task)
        self.assertEqual({self.ids[0], self.ids[1]}, {item['metadata']['canonical_arxiv_id'] for item in packet_values})
        observations = store.one('SELECT count(*) n FROM candidate_observations WHERE job_id=%s', (task['payload']['job_id'],))['n']
        repair.process(final)
        self.assertEqual(packet_count, len(self.children(task)))
        self.assertEqual(observations, store.one('SELECT count(*) n FROM candidate_observations WHERE job_id=%s', (task['payload']['job_id'],))['n'])
        self.assertEqual(self.original_ledger, self.ledger())

    def test_reader_restart_resumes_exact_line_and_byte_offset(self):
        self.make_asset([record(self.ids[0]), record(self.ids[1]), record(self.ids[2])], batch_lines=1)
        for aid in self.ids[:3]: self.existing(aid)
        result, task = self.seeded()
        repair.process(task); saved = self.live(task)
        self.assertEqual(1, saved['cursor']['line_number'])
        self.assertEqual(len(self.raw_lines[0]), saved['cursor']['member_byte_offset'])
        repair.close_all()
        final = self.advance(task, normalize=True)
        self.assertEqual('completed', final['state'])
        values = self.packets(task)
        self.assertEqual([1, 2, 3], sorted(row['metadata']['snapshot_line_number'] for row in values))
        self.assertEqual(3, len(values))
        self.assertEqual(self.original_ledger, self.ledger())

    def test_missing_archive_id_queues_existing_nonforced_repair_and_reports_unresolved(self):
        self.make_asset([record('2501.90001')])
        self.existing(self.ids[0]); result, task = self.seeded()
        with patch('rt_agent.record_repair.oai.fetch_record', side_effect=AssertionError('No network in ZIP repair')):
            waiting = self.advance(task, until='waiting_record_repair')
        self.assertEqual('waiting_children', waiting['state'])
        children = store.rows("SELECT * FROM pipeline_queue WHERE kind='arxiv_record_repair'")
        self.assertEqual(1, len(children))
        self.assertEqual([self.ids[0]], children[0]['payload']['ids'])
        self.assertFalse(children[0]['payload'].get('force', False))
        self.assertEqual(self.campaign_id, children[0]['payload']['campaign_id'])
        self.assertTrue(children[0]['payload'].get('reference_scope'))
        self.assertEqual([], self.children(task))
        store.one("UPDATE pipeline_queue SET state='needs_review' WHERE id=%s RETURNING id", (children[0]['id'],))
        final = self.advance(task)
        self.assertEqual('completed_with_gaps', final['state'])
        self.assertEqual(self.original_ledger, self.ledger())

    def test_tampered_manifest_is_rejected_before_any_metadata_handoff(self):
        self.make_asset([record(self.ids[0])]); self.existing(self.ids[0])
        seeded, task = self.seeded()
        path = Path(seeded['manifest_path']); path.write_bytes(path.read_bytes() + b'\nSYNTHETIC tamper')
        with self.assertRaises((ValueError, acquisition.AcquisitionError)):
            repair.process(task)
        self.assertEqual([], self.children(task))
        self.assertEqual({}, self.live(task)['cursor'])
        self.assertEqual(self.original_ledger, self.ledger())

    def test_missing_native_v1_does_not_infer_a_date_from_latest_or_identifier(self):
        self.make_asset([record(self.ids[0], versions=[
            {'version': 'v2', 'created': 'Thu, 15 Oct 2026 12:00:00 GMT'}])])
        original = self.existing(self.ids[0]); seeded, task = self.seeded()
        waiting = self.advance(task, normalize=True, until='waiting_record_repair')
        self.assertEqual('waiting_children', waiting['state'])
        candidate = self.packets(task)[0]
        self.assertIsNone(candidate['metadata']['first_submitted_at'])
        self.assertEqual('unknown_date', candidate['metadata']['first_submission_status'])
        state = store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s', (original['candidate_id'],))
        self.assertNotIn(state['submission_date_status'], repair.VERIFIED)
        repair_child = store.one("SELECT * FROM pipeline_queue WHERE kind='arxiv_record_repair'")
        self.assertEqual([self.ids[0]], repair_child['payload']['ids'])
        self.assertFalse(repair_child['payload'].get('force', False))
        self.assertEqual(self.original_ledger, self.ledger())

    def test_concurrent_date_conflict_is_preserved_and_not_sent_to_raw_auto_repair(self):
        self.make_asset([record(self.ids[0], first='Tue, 31 Dec 2019 23:30:00 GMT')])
        original = self.existing(self.ids[0]); seeded, task = self.seeded()
        prior_evidence = {'SYNTHETIC_conflict_requires_manual_review': True}
        store.one('''UPDATE paper_index_state SET submission_date_status='date_conflict_needs_review',
            submission_date_evidence=%s WHERE candidate_id=%s RETURNING candidate_id''',
            (Jsonb(prior_evidence), original['candidate_id']))
        final = self.advance(task, normalize=True)
        self.assertEqual('completed_with_gaps', final['state'])
        state = store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s', (original['candidate_id'],))
        self.assertEqual('date_conflict_needs_review', state['submission_date_status'])
        self.assertEqual(prior_evidence, state['submission_date_evidence'])
        self.assertEqual(date(2026, 10, 15), state['first_submitted_at'])
        self.assertIn(original['candidate_key'], final['cursor']['result']['date_conflicts'])
        self.assertEqual(0, store.one("SELECT count(*) n FROM pipeline_queue WHERE kind='arxiv_record_repair'")['n'])
        self.assertEqual(self.original_ledger, self.ledger())

    def test_manual_pause_prevents_source_scan_and_metadata_dispatch(self):
        self.make_asset([record(self.ids[0])]); self.existing(self.ids[0])
        seeded, task = self.seeded()
        paused_error = {'code': 'SYNTHETIC-user-pause'}
        store.one("UPDATE pipeline_queue SET state='paused',error=%s WHERE id=%s RETURNING id", (Jsonb(paused_error), task['id']))
        with patch.object(repair, '_reader', side_effect=AssertionError('Paused task must not open its archive')):
            result = repair.process(task)
        self.assertEqual('paused', result['state'])
        self.assertEqual(paused_error, self.live(task)['error'])
        self.assertEqual({}, self.live(task)['cursor'])
        self.assertEqual([], self.children(task))
        self.assertEqual(self.original_ledger, self.ledger())

    def test_tampered_archive_is_rejected_before_any_metadata_handoff(self):
        self.make_asset([record(self.ids[0])]); self.existing(self.ids[0])
        seeded, task = self.seeded()
        path = Path(self.asset['archive_path'])
        with path.open('ab') as output: output.write(b'SYNTHETIC tampered ZIP bytes')
        with self.assertRaises((ValueError, acquisition.AcquisitionError)):
            repair.process(task)
        self.assertEqual([], self.children(task))
        self.assertEqual(self.original_ledger, self.ledger())

    def test_line_cap_restarts_preserve_every_target_and_native_receipt(self):
        fixtures = [record('2501.90001'), record(self.ids[0]), record(self.ids[1]),
            record('2501.90002'), record(self.ids[2])]
        self.make_asset(fixtures)
        manifest = {'targets': [{'candidate_key': 'arxiv:' + aid} for aid in self.ids[:3]]}
        cursor, selected, committed_lines = {}, [], 0
        for _ in range(10):
            batch, cursor = self.restarted_batch(manifest, cursor, limit=2)
            self.assertLessEqual(batch['lines'], 2); self.assertEqual([], batch['errors'])
            committed_lines += batch['lines']; selected.extend(batch['candidates'])
            if batch['eof']: break
        else: self.fail('Line-bounded restarted reader did not reach EOF')
        self.assertEqual(len(fixtures), committed_lines)
        self.assertEqual(set(self.ids[:3]), {item['metadata']['canonical_arxiv_id'] for item in selected})
        self.assertEqual(3, len(selected))
        self.assert_source_receipts(selected)
        self.assertEqual(self.original_ledger, self.ledger())

    def test_match_cap_stops_before_next_source_record_and_resumes_without_loss(self):
        fixtures = [record('2501.90001'), record(self.ids[0]), record('2501.90002'),
            record(self.ids[1]), record(self.ids[2])]
        self.make_asset(fixtures)
        manifest = {'targets': [{'candidate_key': 'arxiv:' + aid} for aid in self.ids[:3]]}
        first, checkpoint = self.restarted_batch(manifest, limit=100, max_matches=2)
        self.assertEqual(2, len(first['candidates']))
        self.assertEqual(4, checkpoint['line_number'])
        self.assertEqual(sum(map(len, self.raw_lines[:4])), checkpoint['member_byte_offset'])
        self.assertFalse(first['eof'])
        second, final = self.restarted_batch(manifest, checkpoint, limit=100, max_matches=2)
        self.assertTrue(second['eof']); self.assertEqual(5, final['line_number'])
        selected = first['candidates'] + second['candidates']
        self.assertEqual(3, len(selected))
        self.assertEqual(set(self.ids[:3]), {item['metadata']['canonical_arxiv_id'] for item in selected})
        self.assert_source_receipts(selected)
        self.assertEqual(self.original_ledger, self.ledger())

    def test_byte_cap_rewinds_unadmitted_matching_record_before_publish_and_restart(self):
        fixtures = [record('2501.90001'), record(self.ids[0]), record('2501.90002'),
            record(self.ids[1]), record(self.ids[2])]
        self.make_asset(fixtures)
        manifest = {'targets': [{'candidate_key': 'arxiv:' + aid} for aid in self.ids[:3]]}
        budget = len(self.raw_lines[1]) + len(self.raw_lines[3]) - 1
        first, checkpoint = self.restarted_batch(manifest, limit=100, max_matched_bytes=budget)
        self.assertEqual([self.ids[0]], [item['metadata']['canonical_arxiv_id'] for item in first['candidates']])
        self.assertEqual(3, checkpoint['line_number'])
        self.assertEqual(sum(map(len, self.raw_lines[:3])), checkpoint['member_byte_offset'])
        self.assertEqual(hashlib.sha256(self.raw_lines[2]).hexdigest(), checkpoint['last_record']['raw_record_sha256'])
        unadmitted = Path(self.asset['archive_path']).parent / 'existing-date-repair' / 'raw-records' / (hashlib.sha256(self.raw_lines[3]).hexdigest() + '.json')
        self.assertFalse(unadmitted.exists(), 'Overflow record was published before admission')
        selected = list(first['candidates']); committed_lines = first['lines']; cursor = checkpoint
        for _ in range(10):
            batch, cursor = self.restarted_batch(manifest, cursor, limit=100, max_matched_bytes=budget)
            self.assertLessEqual(sum(item['metadata']['metadata_locator']['raw_record_bytes'] for item in batch['candidates']), budget)
            self.assertEqual([], batch['errors'])
            selected.extend(batch['candidates']); committed_lines += batch['lines']
            if batch['eof']: break
        else: self.fail('Byte-bounded restarted reader did not reach EOF')
        self.assertEqual(len(fixtures), committed_lines)
        self.assertEqual(3, len(selected))
        self.assertEqual(set(self.ids[:3]), {item['metadata']['canonical_arxiv_id'] for item in selected})
        self.assert_source_receipts(selected)
        self.assertEqual(self.original_ledger, self.ledger())

    def test_single_matching_record_larger_than_byte_budget_refuses_without_publication(self):
        self.make_asset([record(self.ids[0])])
        manifest = {'targets': [{'candidate_key': 'arxiv:' + self.ids[0]}]}
        with self.assertRaises(acquisition.AcquisitionError):
            self.restarted_batch(manifest, limit=100, max_matched_bytes=len(self.raw_lines[0]) - 1)
        raw_directory = Path(self.asset['archive_path']).parent / 'existing-date-repair' / 'raw-records'
        self.assertFalse(raw_directory.exists() and list(raw_directory.glob('*.json')))
        self.assertEqual(self.original_ledger, self.ledger())

    def test_process_logs_nonnegative_timings_and_identifies_reused_reader(self):
        self.make_asset([record(self.ids[0]), record('2501.90001'), record(self.ids[1])], batch_lines=1)
        for aid in self.ids[:2]: self.existing(aid)
        seeded, task = self.seeded()
        observations = []
        for _ in range(2):
            repair.process(self.live(task))
            details = store.one('''SELECT details FROM pipeline_events WHERE task_id=%s
                AND stage='existing_weak_date_snapshot_repair' ORDER BY id DESC LIMIT1'''.replace('LIMIT1', 'LIMIT 1'), (task['id'],))['details']
            self.assertIn('timings', details)
            timings = details['timings']; observations.append(timings)
            for field in ('manifest_load_seconds', 'reader_open_seconds', 'batch_seconds',
                          'handoff_seconds', 'total_before_commit_seconds'):
                self.assertIsInstance(timings[field], (int, float))
                self.assertGreaterEqual(timings[field], 0)
            self.assertIsInstance(timings['reader_reused'], bool)
        self.assertFalse(observations[0]['reader_reused'])
        self.assertTrue(observations[1]['reader_reused'])
        self.assertEqual(2, self.live(task)['cursor']['line_number'])
        self.assertEqual(self.original_ledger, self.ledger())


if __name__ == '__main__':
    unittest.main()
