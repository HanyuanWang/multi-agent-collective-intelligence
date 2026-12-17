"""Mount alias and migrated-cache security tests, without DB writes/network."""
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(ROOT)]
from rt_agent import storage_paths as paths


class StoredPathTests(unittest.TestCase):
    def test_posix_mount_alias_matches_legacy_windows_slashes_and_case(self):
        mapping = {'D:/ResearchTechnologyIntelligenceAgent-runtime': '/srv/research-runtime'}
        for value in ('D:/ResearchTechnologyIntelligenceAgent-runtime/data/raw/abc',
                      r'd:\researchtechnologyintelligenceagent-runtime\data\raw\abc'):
            self.assertEqual('/srv/research-runtime/data/raw/abc', paths._rewrite(value, mapping, native_os='posix')[0])

    def test_longest_prefix_and_complete_directory_boundary(self):
        mapping = {'D:/legacy': '/srv/archive', 'D:/legacy/data': '/srv/data'}
        self.assertEqual('/srv/data/a', paths._rewrite('D:/legacy/data/a', mapping, native_os='posix')[0])
        self.assertEqual('/srv/archive/database/a', paths._rewrite('D:/legacy/database/a', mapping, native_os='posix')[0])
        with self.assertRaises(ValueError):
            paths._rewrite('D:/legacy-other/a', mapping, native_os='posix')

    def test_unmapped_windows_paths_never_become_posix_relative_files(self):
        with self.assertRaisesRegex(ValueError, 'Unmapped Windows'):
            paths._rewrite('D:/private/outside.json', {}, native_os='posix')
        with self.assertRaisesRegex(ValueError, 'Unmapped Windows'):
            paths._rewrite(Path('D:/private/outside.json'), {}, native_os='posix')

    def test_native_paths_and_unconfigured_windows_behavior_stay_compatible(self):
        original = r'D:\historic\raw\a.json'
        self.assertEqual((original, None), paths._rewrite(original, {}, native_os='nt'))
        normalized_alias = r'D:\historic\nested\..\review.json'
        self.assertEqual((normalized_alias, None), paths._rewrite(normalized_alias, {}, native_os='nt'))
        self.assertEqual(('/srv/native/a.json', None), paths._rewrite('/srv/native/a.json', {}, native_os='posix'))

    def test_traversal_control_characters_device_and_drive_relative_are_rejected(self):
        mapping = {'D:/old': '/srv/data'}
        for value in ('D:/old/../secret', r'D:\old\sub\..\secret', 'D:/old/./a',
                      'D:/old/a\x00b', 'D:relative/a', r'\\server\share\a',
                      r'\\?\D:\old\a', 'D:/old/C:/secret'):
            with self.subTest(value=repr(value)), self.assertRaises(ValueError):
                paths._rewrite(value, mapping, native_os='posix')

    def test_malformed_or_broad_alias_configuration_is_rejected(self):
        mappings = ({'D:/': '/srv'}, {'D:/old': 'relative'}, {'D:/old': '/srv/../etc'},
                    {'D:/old': '/srv', 'd:/OLD': '/other'}, {'D:/old': 'D:/still-windows'},
                    {'//server/share/a': '/srv'}, {'relative': '/srv'}, {'D:/old': 1}, [])
        for mapping in mappings:
            with self.subTest(mapping=mapping), self.assertRaises(ValueError):
                paths._rewrite('D:/old/a', mapping, native_os='posix')
        with patch.dict(os.environ, {'RT_STORED_PATH_MAP': 'not-json'}), self.assertRaises(ValueError):
            paths.stored_path('/srv/a')

    def test_real_mounted_file_bytes_and_original_locator_are_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = r'D:\old-runtime\raw\proof.json'
            expected = b'original immutable source evidence\n'
            (root / 'proof.json').write_bytes(expected)
            record = {'raw_path': original, 'raw_sha256': hashlib.sha256(expected).hexdigest()}
            before = copy.deepcopy(record)
            with patch.dict(os.environ, {'RT_STORED_PATH_MAP': json.dumps({'D:/old-runtime/raw': str(root)})}):
                path = paths.stored_path(record['raw_path'])
                self.assertEqual(expected, path.read_bytes())
                self.assertEqual(record['raw_sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(before, record)

    def test_mapped_symlink_cannot_escape_the_mount(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            mount, outside = root / 'mount', root / 'outside'
            mount.mkdir(); outside.mkdir(); (outside / 'secret').write_text('synthetic fixture')
            try:
                if os.name == 'nt':
                    import _winapi
                    _winapi.CreateJunction(str(outside), str(mount / 'link'))
                else:
                    (mount / 'link').symlink_to(outside, target_is_directory=True)
            except OSError as error:
                self.skipTest('Host cannot create the isolated symlink fixture: ' + type(error).__name__)
            with patch.dict(os.environ, {'RT_STORED_PATH_MAP': json.dumps({'D:/old': str(mount)})}), self.assertRaisesRegex(ValueError, 'escapes'):
                paths.stored_path('D:/old/link/secret')

    def test_real_cached_fulltext_reuse_reads_mapped_bytes_without_rewriting_old_row(self):
        from rt_agent import acquisition, fulltext_runtime
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory) / 'data'; raw = Path(directory) / 'raw'; raw.mkdir(); data.mkdir()
            content = b'SYNTHETIC immutable source body'
            digest = hashlib.sha256(content).hexdigest(); (raw / digest).write_bytes(content)
            row = {'artifact_id': 'synthetic-a', 'version_id': 'synthetic-v', 'version': 'v1',
                   'artifact_key': 'arxiv:2506.10001', 'raw_path': 'D:/legacy/raw/' + digest,
                   'raw_sha256': digest, 'content_status': 'fulltext_acquired', 'sections': 1}
            before = copy.deepcopy(row)
            config = {'RT_DATA_DIR': str(data), 'RT_RAW_DIR': str(raw),
                      'RT_STORED_PATH_MAP': json.dumps({'D:/legacy/raw': str(raw)})}
            with patch.dict(os.environ, config), patch.object(fulltext_runtime.store, 'one', return_value=row):
                result = fulltext_runtime.cached_content({'candidate_key': row['artifact_key']}, {'arxiv_id': '2506.10001v1'})
                self.assertEqual(before, result)
                self.assertTrue(acquisition.allowed_raw_path(paths.stored_path(row['raw_path'])))
            self.assertEqual(before, row)

    def test_c_d_aliases_share_only_the_exact_pinned_acceptance_file(self):
        from rt_agent import coverage_readmodel
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); acceptance = root / 'data' / 'acceptance'; acceptance.mkdir(parents=True)
            body = b'{"source":"SYNTHETIC original review"}'
            (acceptance / 'review.json').write_bytes(body); (acceptance / 'different.json').write_bytes(body)
            sha = hashlib.sha256(body).hexdigest()
            config = {'RT_STORED_PATH_MAP': json.dumps({'D:/old/data': str(root / 'data'), 'C:/old/data': str(root / 'data')})}
            reference = {'path': 'C:/old/data/acceptance/review.json', 'sha256': sha}
            decision = {'accepted': True, 'evidence_path': 'D:/old/data/acceptance/review.json', 'evidence_sha256': sha}
            with patch.dict(os.environ, config), patch.object(coverage_readmodel.store, 'ROOT', root):
                self.assertTrue(coverage_readmodel._same_duplicate_review_reference(reference, decision))
                decision['evidence_path'] = 'D:/old/data/acceptance/different.json'
                self.assertFalse(coverage_readmodel._same_duplicate_review_reference(reference, decision))
                decision['evidence_path'] = 'D:/unmapped/review.json'
                self.assertFalse(coverage_readmodel._same_duplicate_review_reference(reference, decision))


if __name__ == '__main__':
    unittest.main()
