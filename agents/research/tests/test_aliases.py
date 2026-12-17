"""Synthetic real-PostgreSQL alias tests; no production records are modified."""
from pathlib import Path
import sys
import unittest
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from test_store import IsolatedPostgresTest
from rt_agent import aliases, monitor_store as ms, store


class CandidateAliasTests(IsolatedPostgresTest):
    def candidates(self, repository_id=None, url=None):
        url = url or 'https://github.com/example/synthetic-' + uuid.uuid4().hex
        job = self.new_job()
        metadata = {'synthetic': True}
        if repository_id:
            metadata['repository_id'] = repository_id
        # Build historical fixtures before exercising resolution explicitly. This
        # remains valid when the production save_page hook resolves new rows.
        with patch.object(aliases, 'resolve_repository', return_value=0):
            saved = ms.save_page(job, {'candidates': [{'kind': 'repository', 'url': url, 'title': 'SYNTHETIC repository', 'metadata': metadata}],
                                      'coverage': {'endpoint': 'https://api.github.com/repos/example/synthetic', 'synthetic': True}})[0]
        return store.one('SELECT * FROM research_candidates WHERE id=%s', (saved['candidate_id'],))

    def test_alias_preserves_all_candidates_versions_and_observations(self):
        url = 'https://github.com/example/synthetic-' + uuid.uuid4().hex
        unknown = self.candidates(url=url)
        known = self.candidates(123456, url)
        before = {table: store.one('SELECT count(*) AS n FROM ' + table)['n'] for table in
                  ('research_candidates','candidate_versions','candidate_observations','research_entity_evidence')}
        with store.connection() as conn:
            self.assertEqual(1, aliases.resolve_repository(conn, known))
            self.assertEqual(0, aliases.resolve_repository(conn, known))
        row = store.one('SELECT * FROM candidate_aliases WHERE alias_candidate_id=%s', (unknown['id'],))
        self.assertEqual(known['id'], row['canonical_candidate_id'])
        self.assertEqual('123456', row['repository_id'])
        self.assertEqual('resolved', row['status'])
        self.assertIn('no official implementation', row['evidence']['claim_boundary'])
        for table, count in before.items():
            self.assertEqual(count, store.one('SELECT count(*) AS n FROM ' + table)['n'])

    def test_existing_alias_is_never_retargeted_to_recreated_repository_id(self):
        url = 'https://github.com/example/synthetic-' + uuid.uuid4().hex
        unknown = self.candidates(url=url)
        first = self.candidates(321654, url)
        with store.connection() as conn:
            aliases.resolve_repository(conn, first)
        recreated = self.candidates(654321, url)
        with store.connection() as conn:
            self.assertEqual(0, aliases.resolve_repository(conn, recreated))
        alias = store.one('SELECT * FROM candidate_aliases WHERE alias_candidate_id=%s', (unknown['id'],))
        self.assertEqual(first['id'], alias['canonical_candidate_id'])
        self.assertEqual('321654', alias['repository_id'])
        conflict = store.one('SELECT * FROM candidate_alias_conflicts WHERE alias_candidate_id=%s', (unknown['id'],))
        self.assertEqual(recreated['id'], conflict['proposed_canonical_candidate_id'])
        self.assertEqual('existing_alias_not_retargeted', conflict['reason'])

    def test_two_known_ids_at_same_url_leave_unknown_unresolved(self):
        url = 'https://github.com/example/synthetic-' + uuid.uuid4().hex
        unknown = self.candidates(url=url)
        first = self.candidates(222333, url)
        second = self.candidates(333222, url)
        with store.connection() as conn:
            self.assertEqual(0, aliases.resolve_repository(conn, first))
            self.assertEqual(0, aliases.resolve_repository(conn, second))
        self.assertIsNone(store.one('SELECT * FROM candidate_aliases WHERE alias_candidate_id=%s', (unknown['id'],)))
        self.assertIsNotNone(store.one('SELECT * FROM research_candidates WHERE id=%s', (first['id'],)))
        self.assertIsNotNone(store.one('SELECT * FROM research_candidates WHERE id=%s', (second['id'],)))

    def test_case_trailing_git_and_default_port_normalize_but_nested_urls_do_not(self):
        slug = 'synthetic-' + uuid.uuid4().hex
        unknown = self.candidates(url='https://GitHub.com:443/Example/' + slug.upper() + '.git/')
        known = self.candidates(777888, 'https://github.com/example/' + slug)
        with store.connection() as conn:
            self.assertEqual(1, aliases.resolve_repository(conn, known))
        alias = store.one('SELECT * FROM candidate_aliases WHERE alias_candidate_id=%s', (unknown['id'],))
        self.assertEqual('https://github.com/example/' + slug, alias['canonical_url'])
        self.assertIsNone(aliases.repository_url('https://github.com/example/' + slug + '/issues/1'))
        self.assertIsNone(aliases.repository_url('https://evil.example/example/' + slug))
        self.assertIsNone(aliases.repository_url('https://secret@github.com/example/' + slug))

    def test_unresolved_urls_and_mismatched_id_evidence_cannot_create_alias(self):
        unknown = self.candidates()
        with store.connection() as conn:
            self.assertEqual(0, aliases.resolve_repository(conn, unknown))
        known = self.candidates(999888)
        invalid = dict(known, metadata={'repository_id': 888999})
        with store.connection() as conn:
            self.assertEqual(0, aliases.resolve_repository(conn, invalid))


if __name__ == '__main__':
    unittest.main()
