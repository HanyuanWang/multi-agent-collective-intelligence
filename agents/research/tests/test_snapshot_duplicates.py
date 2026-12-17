"""No database/network: validate the authenticated original source review."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(ROOT)]
from rt_agent import snapshot_duplicates as review

NAME = 'snapshot-duplicate-audit-20261103T120802889774Z-47309ec5655c48fdbfda355ad58a34eb-header-validated.json'


class SnapshotDuplicateReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = ROOT / 'data/acceptance' / NAME
        if not cls.path.is_file():
            raise unittest.SkipTest('Pinned immutable source-review artifact missing; no verification claimed')
        cls.document = json.loads(cls.path.read_text('utf-8'))
        cls.original = json.loads(Path(cls.document['original_replay_evidence_path']).read_text('utf-8'))
        cls.manifest = json.loads((ROOT / 'config/arxiv_snapshot_manifest_310.json').read_text('utf-8-sig'))

    def setUp(self):
        self.report, self.original = copy.deepcopy(self.document), copy.deepcopy(type(self).original)
        self.scope = copy.deepcopy(self.report['target_scope'])
        self.asset = {'id': review.SNAPSHOT_ID, 'state': 'verified', 'verified_at': '2026-11-03T18:00:00+08:00',
            'archive_sha256': self.report['archive_sha256'], 'archive_bytes': self.manifest['expected_archive_bytes'],
            'downloaded_bytes': self.manifest['expected_archive_bytes'], 'archive_path': self.report['archive_path'],
            'member_name': self.report['member_name'], 'member_crc32': self.report['member_crc32'],
            'member_uncompressed_bytes': self.manifest['expected_member_bytes'], 'source_manifest': copy.deepcopy(self.manifest)}
        self.scan = {'id': self.report['scan_task_id'], 'snapshot_id': self.asset['id'], 'state': 'completed_with_gaps',
            'total_records': review.SOURCE_LINES, 'line_number': review.SOURCE_LINES, 'matched_records': review.SELECTED_UNIQUE,
            'duplicate_records': review.DUPLICATE_LINES, 'unparsed_records': 0, 'unknown_date_records': 0,
            'cursor': {'target_scope': self.scope, 'line_number': review.SOURCE_LINES,
                'member_byte_offset': self.asset['member_uncompressed_bytes'], 'audit_path': self.report['source_id_inventory_path']}}
        self.reference = {'path': str(self.path), 'sha256': review.HEADER_SHA256}

    def validate(self):
        return review._validate_report(self.asset, self.scan, self.scope, self.report, self.original)

    def modify_native_record_in_both(self, change):
        change(self.report['collisions'][0]['first_record'])
        change(self.original['collisions'][0]['first_record'])

    def test_real_pinned_review_accepts_only_target_scope_and_keeps_global_anomaly(self):
        before = copy.deepcopy(self.scan)
        result = review.review(self.asset, self.scan, self.scope, self.reference)
        self.assertTrue(result['accepted'], result.get('error'))
        self.assertEqual(93, result['acknowledged_duplicate_lines'])
        self.assertEqual(174, result['source_observations_checked'])
        self.assertTrue(result['global_source_anomalies_remain'])
        self.assertFalse(result['global_source_integrity_passed'])
        self.assertEqual('completed_with_gaps', result['global_scan_state'])
        self.assertEqual(before, self.scan)

    def test_file_flags_or_matching_reference_text_cannot_bypass_actual_digest(self):
        for reference in (None, {'accepted': True}, dict(self.reference, sha256='0' * 64)):
            self.assertFalse(review.review(self.asset, self.scan, self.scope, reference)['accepted'])
        with tempfile.TemporaryDirectory(prefix='SYNTHETIC-duplicate-review-') as directory:
            path = Path(directory) / 'forged.json'
            fake = dict(self.report, accepted=True, verified=True)
            fake['colliding_source_ids'] = 80
            path.write_text(json.dumps(fake), encoding='utf-8')
            with patch.object(review, 'ACCEPTANCE_ROOT', Path(directory)):
                result = review.review(self.asset, self.scan, self.scope, {'path': str(path), 'sha256': review.HEADER_SHA256})
            self.assertFalse(result['accepted'])
            self.assertEqual('review_file_digest_mismatch', result['error'])

    def test_reference_cannot_escape_acceptance_even_with_exact_authenticated_bytes(self):
        with tempfile.TemporaryDirectory(prefix='SYNTHETIC-outside-review-') as directory:
            path = Path(directory) / NAME
            path.write_bytes(self.path.read_bytes())
            result = review.review(self.asset, self.scan, self.scope, dict(self.reference, path=str(path)))
            self.assertFalse(result['accepted'])
            self.assertEqual('review_path_outside_acceptance', result['error'])

    def test_incomplete_archive_or_different_source_receipt_rejected(self):
        for field, value in [('state', 'downloaded'), ('verified_at', None), ('member_crc32', None),
                             ('archive_sha256', 'a' * 64), ('downloaded_bytes', 0),
                             ('member_uncompressed_bytes', 1), ('archive_path', 'D:/elsewhere/source.zip')]:
            with self.subTest(field=field):
                asset = copy.deepcopy(self.asset); asset[field] = value
                self.assertFalse(review.review(asset, self.scan, self.scope, self.reference)['accepted'])

    def test_scope_count_source_and_global_status_mismatches_rejected(self):
        for field, value in [('state', 'completed'), ('duplicate_records', 92), ('matched_records', 316571),
                             ('total_records', 3233619), ('line_number', 3233619), ('unparsed_records', 1),
                             ('unknown_date_records', 1), ('id', 'different-source-scan')]:
            with self.subTest(field=field):
                scan = copy.deepcopy(self.scan); scan[field] = value
                self.assertFalse(review.review(self.asset, scan, self.scope, self.reference)['accepted'])
        scope = dict(self.scope, start_date='2023-11-03')
        self.assertFalse(review.review(self.asset, self.scan, scope, self.reference)['accepted'])
        scope = dict(self.scope, categories=self.scope['categories'][:-1])
        self.assertFalse(review.review(self.asset, self.scan, scope, self.reference)['accepted'])

    def test_unknown_or_target_native_v1_rejected_even_when_claimed_flags_say_outside(self):
        for raw_date in ('invalid', 'Wed, 1 Jan 2025 12:00:00 GMT'):
            with self.subTest(raw_date=raw_date):
                self.setUp()
                def change(record):
                    record['native_version_history'] = [{'version': 'v1', 'created': raw_date}]
                    record['native_v1_created'] = raw_date
                    record['v1_date_utc'] = None if raw_date == 'invalid' else '2025-01-01T12:00:00+00:00'
                    record['selected_target_record'] = False
                self.modify_native_record_in_both(change)
                with self.assertRaises(ValueError):
                    self.validate()

    def test_selected_inventory_collision_and_same_count_identity_substitution_rejected(self):
        self.report['collisions'][0]['selected_source_inventory'] = {'first_line': 1}
        with self.assertRaisesRegex(ValueError, 'selected_inventory_collision'):
            self.validate()
        self.setUp()
        self.report['collisions'][0]['normalized_arxiv_id'] = 'hep-th/9901001'
        with self.assertRaises(ValueError):
            self.validate()

    def test_reused_line_offset_or_invalid_record_sha_rejected(self):
        for field, value in [('line_number', 1), ('member_byte_offset', -1), ('raw_record_sha256', 'invalid')]:
            with self.subTest(field=field):
                self.setUp()
                self.modify_native_record_in_both(lambda record: record.update({field: value}))
                with self.assertRaises(ValueError):
                    self.validate()
        self.setUp()
        repeated = self.report['collisions'][0]['duplicate_records'][0]
        repeated['line_number'] = self.report['collisions'][0]['first_record']['line_number']
        self.original['collisions'][0]['duplicate_records'][0]['line_number'] = repeated['line_number']
        with self.assertRaises(ValueError):
            self.validate()

    def test_source_url_and_native_ascii_alias_mismatches_rejected(self):
        for field, value in [('source_url', 'https://example.org/mirror'), ('raw_source_id', 'arxiv:hep-th/9901001'),
                             ('archive_sha256', 'b' * 64), ('member', 'other-member')]:
            with self.subTest(field=field):
                self.setUp()
                self.modify_native_record_in_both(lambda record: record.update({field: value}))
                with self.assertRaises(ValueError):
                    self.validate()
