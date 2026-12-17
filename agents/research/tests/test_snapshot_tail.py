"""Real synthetic ZIP -> scanner -> COPY -> tail acquisition acceptance tests.

All database writes use the inherited unique synthetic schema. ZIPs, source-ID
audits and immutable gzip packets remain in new synthetic temporary directories.
No network acquisition or production queue/table modifications occur here.
"""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import uuid
import zipfile
from datetime import date
from unittest.mock import patch

from tests.test_store import IsolatedPostgresTest
from psycopg.types.json import Jsonb
from rt_agent import acceptance, arxiv_monitor, bulk_l1, bulk_snapshot_scan as scanner, history, snapshot_tail, store


class SnapshotTailTests(IsolatedPostgresTest):
    def setUp(self):
        self.directory = Path(tempfile.mkdtemp(prefix='rt-synthetic-snapshot-tail-'))
        env = patch.dict(os.environ, {'RT_BULK_DIR': str(self.directory), 'RT_BULK_SNAPSHOT_DIR': str(self.directory)})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(scanner.close_all)
        self.sid = 'SYNTHETIC-' + uuid.uuid4().hex
        self.cid = 'SYNTHETIC-' + uuid.uuid4().hex
        seed = int(uuid.uuid4().hex[:8], 16)
        self.ids = ['25%02d.%05d' % (seed % 12 + 1, (seed + i) % 90000 + 10000) for i in range(3)]
        self.wanted = ['cs.AI', 'cs.CR']
        config = {'core': ['cs.AI'], 'cross': ['cs.CR'], 'science': [],
                  'preferred_metadata_prefix': 'arXivRaw', 'required_audit_days': ['2025-01-01']}
        self.campaign = store.one('''INSERT INTO historical_campaigns(id,identity_key,target_start,target_end,
          harvest_cutoff,earliest_datestamp,config,discovery)
          VALUES(%s,%s,'2024-11-03','2026-11-02','2026-11-03','2007-01-01',%s,'{"synthetic":true}') RETURNING *''',
                                  (self.cid, self.cid, Jsonb(config)))
        for category in self.wanted:
            store.one('''INSERT INTO historical_partitions(id,campaign_id,identity_key,category,scope_type,set_spec,
              metadata_prefix,start_datestamp,end_datestamp) VALUES(%s,%s,%s,%s,%s,%s,'arXivRaw','2024-11-03','2024-11-30') RETURNING id''',
                      (store.identifier(), self.cid, store.identifier(), category,
                       'core' if category == 'cs.AI' else 'cross', 'SYNTHETIC:' + category))
        records = [self.record(self.ids[0], 'cs.AI'), self.record(self.ids[1], 'cs.CR')]
        member = 'arxiv-metadata-oai-snapshot.json'
        raw = b''.join((json.dumps(record) + '\n').encode() for record in records)
        path = self.directory / (self.sid + '.zip')
        with zipfile.ZipFile(path, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(member, raw)
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo(member)
        self.manifest = {'dataset': 'Cornell-University/arxiv', 'dataset_version': 310,
                         'source_url': 'https://www.kaggle.com/datasets/Cornell-University/arxiv/versions/310',
                         'member_name': member, 'expected_archive_bytes': path.stat().st_size,
                         'expected_member_bytes': len(raw), 'metadata_updated_at': '2026-10-31T23:52:22.713Z',
                         'target_categories': self.wanted, 'target_start': '2024-11-03', 'target_end': '2026-11-02',
                         'synthetic': True}
        self.asset = store.one('''INSERT INTO bulk_snapshot_assets(id,source_manifest,archive_path,partial_path,
          archive_sha256,archive_bytes,downloaded_bytes,member_name,member_uncompressed_bytes,member_crc32,state,verified_at)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'verified',now()) RETURNING *''',
                               (self.sid, Jsonb(self.manifest), str(path), str(path) + '.part',
                                hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_size, path.stat().st_size,
                                member, len(raw), info.CRC))
        with store.connection() as conn:
            self.scan_id = history.enqueue(conn, 'historical', 'bulk_snapshot_scan', self.sid,
                {'snapshot_id': self.sid, 'categories': self.wanted, 'start_date': '2024-11-03',
                 'end_date': '2026-11-02', 'batch_lines': 1, 'priority': 'synthetic_test'})

    @staticmethod
    def record(aid, category):
        return {'id': aid, 'title': 'SYNTHETIC TEST snapshot metadata fixture',
                'abstract': 'SYNTHETIC TEST source metadata only.', 'authors': 'Test Author',
                'authors_parsed': [['Author', 'Test', '']], 'categories': category,
                'versions': [{'version': 'v1', 'created': 'Wed, 1 Jan 2025 12:00:00 GMT'},
                             {'version': 'v2', 'created': 'Fri, 30 Oct 2026 12:00:00 GMT'}],
                'update_date': '2026-10-31'}

    def refreshed_campaign(self):
        return store.one('SELECT * FROM historical_campaigns WHERE id=%s', (self.cid,))

    def scan(self):
        for _ in range(10):
            scanner.process(store.one('SELECT * FROM pipeline_queue WHERE id=%s', (self.scan_id,)))
            row = store.one('SELECT * FROM bulk_snapshot_scans WHERE id=%s', (self.scan_id,))
            if row['state'] == 'completed':
                return row
        self.fail('Synthetic archive did not reach clean EOF')

    def normalize(self):
        tasks = store.rows("SELECT * FROM pipeline_queue WHERE kind='bulk_metadata_page' AND payload->>'snapshot_id'=%s", (self.sid,))
        for task in tasks:
            while True:
                bulk_l1.process(task)
                task = store.one('SELECT * FROM pipeline_queue WHERE id=%s', (task['id'],))
                if task['state'] == 'completed':
                    break

    def plan_tail(self):
        planned = snapshot_tail.seed(self.cid, self.sid)
        self.assertEqual('2026-10-24', planned['tail_from'])
        self.assertEqual('2026-11-03', planned['tail_through'])
        return planned

    def complete_tail(self, planned):
        store.one("""UPDATE historical_partitions SET state='completed',pagination_complete=true,completed_at=now()
          WHERE id=ANY(%s) RETURNING id""", (planned['partition_ids'],))

    def ready(self):
        self.scan()
        self.normalize()
        planned = self.plan_tail()
        self.complete_tail(planned)
        self.assertTrue(snapshot_tail.progress(self.refreshed_campaign())['passed'])
        return planned

    def test_actual_scanner_packets_copy_strong_dates_and_source_ids_reconcile(self):
        self.ready()
        result = snapshot_tail.progress(self.refreshed_campaign())
        self.assertEqual(2, result['source_inventory']['counts']['selected_unique_ids'])
        self.assertEqual(2, result['source_inventory_reconciliation']['expected_from_source_inventory'])
        self.assertEqual(0, result['source_inventory_reconciliation']['missing_source_observations'])
        self.assertEqual(2, result['completed_partitions'])
        for aid in self.ids[:2]:
            row = store.one('''SELECT c.metadata,p.* FROM research_candidates c JOIN paper_index_state p ON p.candidate_id=c.id
              WHERE c.candidate_key=%s''', ('arxiv:' + aid,))
            self.assertEqual('verified_snapshot_v1_history', row['submission_date_status'])
            self.assertEqual(date(2025, 1, 1), row['first_submitted_at'])
            self.assertEqual(row['first_submitted_at'], row['index_date'])
            self.assertEqual(self.asset['archive_sha256'], row['submission_date_evidence']['archive_sha256'])
            self.assertEqual(self.asset['member_name'], row['submission_date_evidence']['locator']['member'])
            self.assertEqual('source_name_not_verified_identity', row['metadata']['authors'][0]['identity_status'])
        self.assertGreater(sum(row['n'] for row in result['handoff_queue'] if row['kind'] == 'bulk_taxonomy_page'), 0)

    def test_pending_l1_chunks_block_even_when_archive_and_tail_are_complete(self):
        self.scan()
        self.complete_tail(self.plan_tail())
        result = snapshot_tail.progress(self.refreshed_campaign())
        self.assertFalse(result['passed'])
        self.assertEqual(2, result['pending_metadata_chunks'])
        self.normalize()
        self.assertTrue(snapshot_tail.progress(self.refreshed_campaign())['passed'])

    def test_snapshot_scope_mismatch_cannot_enable_or_pass_bootstrap(self):
        changed = dict(self.manifest, target_categories=['cs.AI'])
        store.one('UPDATE bulk_snapshot_assets SET source_manifest=%s WHERE id=%s RETURNING id', (Jsonb(changed), self.sid))
        with self.assertRaisesRegex(ValueError, 'selection differs'):
            snapshot_tail.seed(self.cid, self.sid)
        self.assertNotIn('bulk_bootstrap_asset', self.refreshed_campaign()['config'])
        store.one('UPDATE bulk_snapshot_assets SET source_manifest=%s WHERE id=%s RETURNING id', (Jsonb(self.manifest), self.sid))
        self.ready()
        scan = store.one('SELECT * FROM bulk_snapshot_scans WHERE id=%s', (self.scan_id,))
        with sqlite3.connect(scan['cursor']['audit_path']) as db:
            scope = dict(scan['cursor']['target_scope'], categories=['cs.AI'])
            db.execute("UPDATE scan_meta SET value=? WHERE key='scope'", (json.dumps(scope),))
        result = snapshot_tail.progress(self.refreshed_campaign())
        self.assertFalse(result['passed'])
        self.assertEqual('completed_scan_scope_differs_from_campaign', result['error'])

    def test_missing_or_incomplete_tail_never_becomes_a_completed_range(self):
        self.scan()
        self.normalize()
        store.one("UPDATE historical_campaigns SET config=config||%s WHERE id=%s RETURNING id",
                  (Jsonb({'bulk_bootstrap_asset': self.sid}), self.cid))
        result = snapshot_tail.progress(self.refreshed_campaign())
        self.assertFalse(result['passed'])
        self.assertEqual(2, len(result['remaining_ranges']))
        self.assertTrue(all(row['state'] == 'not_planned' for row in result['remaining_ranges']))
        planned = self.plan_tail()
        self.complete_tail(planned)
        store.one('UPDATE historical_partitions SET pagination_complete=false WHERE id=%s RETURNING id', (planned['partition_ids'][0],))
        result = snapshot_tail.progress(self.refreshed_campaign())
        self.assertFalse(result['passed'])
        self.assertEqual(1, len(result['remaining_ranges']))

    def test_date_conflict_and_missing_source_observation_block(self):
        self.ready()
        candidate = store.one('SELECT id FROM research_candidates WHERE candidate_key=%s', ('arxiv:' + self.ids[0],))
        store.one("UPDATE paper_index_state SET submission_date_status='date_conflict_needs_review' WHERE candidate_id=%s RETURNING candidate_id", (candidate['id'],))
        result = snapshot_tail.progress(self.refreshed_campaign())
        self.assertFalse(result['passed'])
        self.assertEqual(1, result['source_inventory_reconciliation']['dates_unverified'])
        store.one("UPDATE paper_index_state SET submission_date_status='verified_snapshot_v1_history' WHERE candidate_id=%s RETURNING candidate_id", (candidate['id'],))
        different_job = self.new_job()
        store.one('UPDATE candidate_observations SET job_id=%s WHERE candidate_id=%s AND job_id=%s RETURNING id',
                  (different_job['id'], candidate['id'], self.scan_id))
        result = snapshot_tail.progress(self.refreshed_campaign())
        self.assertFalse(result['passed'])
        self.assertEqual(1, result['source_inventory_reconciliation']['missing_source_observations'])

    def test_same_count_swapped_pg_identity_set_is_not_source_reconciliation(self):
        self.ready()
        store.one('UPDATE bulk_snapshot_record_ids SET arxiv_id=%s WHERE snapshot_id=%s AND arxiv_id=%s RETURNING arxiv_id',
                  (self.ids[2], self.sid, self.ids[1]))
        store.one('UPDATE research_candidates SET candidate_key=%s WHERE candidate_key=%s RETURNING id',
                  ('arxiv:' + self.ids[2], 'arxiv:' + self.ids[1]))
        result = snapshot_tail.progress(self.refreshed_campaign())
        self.assertFalse(result['passed'], 'Equal source/local counts cannot prove exact ID membership')

    def test_pending_tail_normalization_blocks_exhausted_acquisition(self):
        planned = self.ready()
        with store.connection() as conn:
            tid = history.enqueue(conn, 'normalization', 'metadata_page', 'SYNTHETIC tail-normalization:' + self.cid,
                                  {'partition_id': planned['partition_ids'][0], 'candidates': []})
        self.assertFalse(snapshot_tail.progress(self.refreshed_campaign())['passed'])
        store.one("UPDATE pipeline_queue SET state='completed',completed_at=now() WHERE id=%s RETURNING id", (tid,))
        self.assertTrue(snapshot_tail.progress(self.refreshed_campaign())['passed'])

    def test_bad_eof_or_archive_integrity_receipt_cannot_pass(self):
        self.ready()
        store.one('UPDATE bulk_snapshot_assets SET downloaded_bytes=downloaded_bytes-1 WHERE id=%s RETURNING id', (self.sid,))
        self.assertFalse(snapshot_tail.progress(self.refreshed_campaign())['passed'])
        store.one('UPDATE bulk_snapshot_assets SET downloaded_bytes=archive_bytes WHERE id=%s RETURNING id', (self.sid,))
        scan = store.one('SELECT * FROM bulk_snapshot_scans WHERE id=%s', (self.scan_id,))
        with sqlite3.connect(scan['cursor']['audit_path']) as db:
            db.execute("UPDATE scan_meta SET value='false' WHERE key='scan_complete'")
        result = snapshot_tail.progress(self.refreshed_campaign())
        self.assertFalse(result['passed'])
        self.assertIn('completed archive receipt', result['error'])

    def test_valid_snapshot_and_tail_are_acquisition_only_independent_census_still_blocks_acceptance(self):
        self.ready()
        for category, aid in zip(self.wanted, self.ids):
            store.one('''INSERT INTO coverage_audits(id,campaign_id,category,sample_start,sample_end,state,
              source_total,source_ids,missing_ids,source_evidence,checked_at)
              VALUES(%s,%s,%s,'2025-01-01','2025-01-01','verified',1,%s,'[]',%s,now()) RETURNING id''',
                      (store.identifier(), self.cid, category, Jsonb([aid]),
                       Jsonb([{'synthetic':True,'source_url':'https://example.org/SYNTHETIC-stratum',
                         'raw_sha256':'b'*64,'reference_generation':1,'source_ids':[aid],
                         'coverage':{'synthetic':True,'calendar_date_policy':arxiv_monitor.DATE_SCOPE_POLICY,
                           'calendar_date_bounds':arxiv_monitor.calendar_date_bounds(
                               {'start_date':'2025-01-01','end_date':'2025-01-01'}),
                           'endpoint':'https://export.arxiv.org/api/query?SYNTHETIC',
                           'total_reported':1,'raw_sha256':'b'*64,'raw_path':'SYNTHETIC/stratum.xml',
                           'unparsed_entries':[]}}])))
        report = acceptance.evaluate(self.cid, 'arxiv_configured_categories', sample_assertions=[])
        level = report['levels']['arxiv_metadata']
        self.assertTrue(level['raw_oai']['passed'])
        self.assertTrue(level['raw_oai']['official_snapshot_bootstrap']['passed'])
        self.assertTrue(level['stratified_checks']['passed'])
        self.assertFalse(level['submission_census']['verified_complete'])
        self.assertFalse(level['passed'])
        self.assertFalse(report['passed'])
        self.assertIn('submission_reference_unverified', [blocker['code'] for blocker in report['blockers']])
        self.assertFalse(report['requested_product_fully_verified'])
