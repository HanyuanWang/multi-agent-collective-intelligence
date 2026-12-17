"""Actual file corruption, byte budgets and resume witness tests; no DB/network."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('server_storage_audit', ROOT / 'scripts/audit_server_storage_paths.py')
audit = importlib.util.module_from_spec(spec); spec.loader.exec_module(audit)


class ServerStorageAuditTests(unittest.TestCase):
    def fixture(self, directory):
        path = Path(directory) / 'source.raw'; body = b'SYNTHETIC immutable source'
        path.write_bytes(body)
        return path, {'source_table': 'SYNTHETIC', 'id': 'synthetic-v1', 'path': str(path),
                      'sha256': hashlib.sha256(body).hexdigest(), 'expected_bytes': len(body)}

    def test_verified_source_claim_and_record_remain_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            path, row = self.fixture(directory); original = copy.deepcopy(row)
            result = audit.inspect(row, maximum_hash_bytes=1024)
            self.assertTrue(result['hash_verified']); self.assertEqual(original, row)
            self.assertEqual(row['sha256'], result['actual_sha256'])

    def test_tampered_bytes_and_wrong_declared_size_never_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            path, row = self.fixture(directory)
            bad_size = audit.inspect(dict(row, expected_bytes=1), maximum_hash_bytes=1024)
            self.assertFalse(bad_size['hash_verified']); self.assertIn('size_mismatch', bad_size['error'])
            path.write_bytes(b'X' * row['expected_bytes'])
            bad_body = audit.inspect(row, maximum_hash_bytes=1024)
            self.assertFalse(bad_body['hash_verified']); self.assertIn('SHA256_mismatch', bad_body['error'])

    def test_large_source_is_deferred_until_explicit_full_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            path, row = self.fixture(directory)
            deferred = audit.inspect(row, maximum_hash_bytes=1)
            self.assertTrue(deferred['hash_deferred']); self.assertFalse(deferred['hash_verified'])
            full = audit.inspect(row, maximum_hash_bytes=1, hash_large_files=True)
            self.assertTrue(full['hash_verified']); self.assertFalse(full['hash_deferred'])

    def test_resume_requires_same_claim_file_and_stat_then_rechecks_changed_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path, row = self.fixture(directory)
            first = audit.inspect(row, maximum_hash_bytes=1024)
            resumed = audit.inspect(row, maximum_hash_bytes=1, prior=first)
            self.assertTrue(resumed['hash_verified']); self.assertTrue(resumed['reused_checkpoint'])
            changed_claim = audit.inspect(dict(row, id='different-version'), maximum_hash_bytes=1, prior=first)
            self.assertFalse(changed_claim['hash_verified']); self.assertTrue(changed_claim['hash_deferred'])
            path.write_bytes(b'X' * row['expected_bytes'])
            modified = path.stat().st_mtime_ns + 10_000_000
            os.utime(path, ns=(modified, modified))
            changed_file = audit.inspect(row, maximum_hash_bytes=1024, prior=first)
            self.assertFalse(changed_file['reused_checkpoint']); self.assertFalse(changed_file['hash_verified'])
            self.assertIn('SHA256_mismatch', changed_file['error'])

    def test_mapped_access_keeps_original_windows_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            path, row = self.fixture(directory)
            row['path'] = 'D:/legacy-runtime/raw/source.raw'; before = copy.deepcopy(row)
            with patch.dict(os.environ, {'RT_STORED_PATH_MAP': json.dumps({'D:/legacy-runtime/raw': directory})}):
                result = audit.inspect(row, maximum_hash_bytes=1024)
            self.assertTrue(result['hash_verified'])
            self.assertEqual(str(path.resolve()), result['access_path'])
            self.assertEqual(before, result['source']); self.assertEqual(before, row)


if __name__ == '__main__':
    unittest.main()
