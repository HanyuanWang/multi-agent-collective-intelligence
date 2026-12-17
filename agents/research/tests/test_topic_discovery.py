"""Exact reuse, immutable originals, sourced graph and network-free reads."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from rt_agent import store, topic_discovery as d
from test_store import IsolatedPostgresTest


class DiscoveryPureTests(unittest.TestCase):
    def test_unknown_counts_and_code_stay_unknown(self):
        raw = {'id': 'https://openalex.org/W123', 'title': 'SYNTHETIC'}
        item = d.normalize_work('openalex', raw)
        self.assertIsNone(item['metadata']['citation_count'])
        self.assertIsNone(item['metadata']['code_url'])
        raw['cited_by_count'] = 0
        self.assertEqual(d.normalize_work('openalex', raw)['metadata']['citation_count'], 0)

    def test_arxiv_doi_is_exact_identity(self):
        self.assertEqual(d.identifiers({'doi': 'https://doi.org/10.48550/arXiv.2501.12345'})['arxiv'], '2501.12345')
        self.assertEqual(d.identifiers({'title': 'Paper 2501.12345'}), {})

    def test_key_and_limit_errors_are_truthful(self):
        self.assertEqual(d.failure_reason(403, b'API key required'), 'required_key_or_authorization')
        self.assertEqual(d.failure_reason(429, b'Rate limit'), 'rate_limited')
        self.assertEqual(d.failure_reason(403, b'Forbidden'), 'access_forbidden')

    def test_external_arxiv_query_cannot_inject_query_operators(self):
        url = d.search_urls('" OR all:physics', 1, False)['arxiv']
        from urllib.parse import parse_qs, urlsplit
        self.assertEqual(parse_qs(urlsplit(url).query)['search_query'], ['all:"OR all:physics"'])


class DiscoveryDatabaseTests(IsolatedPostgresTest):
    def setUp(self):
        self.job = self.new_job()
        self.task = {'id': self.job['id'], 'payload': {'metadata_only': True}}
        self.receipt = {'source_url': 'https://api.openalex.org/works?search=SYNTHETIC', 'response_sha256': 'a' * 64}

    def test_exact_doi_reuses_old_candidate_without_changing_versions(self):
        from rt_agent import monitor_store
        doi = '10.1234/synthetic-' + store.identifier()
        original = {'kind': 'paper', 'url': 'https://arxiv.org/abs/2501.12345', 'title': 'SYNTHETIC ORIGINAL',
                    'metadata': {'doi': doi, 'arxiv_id': '2501.12345', 'abstract': 'original immutable metadata'}}
        saved = monitor_store.save_page(self.job, {'candidates': [original]})[0]
        before = store.one('SELECT metadata,current_metadata_version,title FROM research_candidates WHERE id=%s', (saved['candidate_id'],))
        candidate = d.normalize_work('openalex', {'id': 'https://openalex.org/W12345', 'title': 'SOURCE NEW TITLE', 'doi': doi, 'cited_by_count': 17})
        result = d.save_work(self.task, 'openalex', candidate, self.receipt)
        after = store.one('SELECT metadata,current_metadata_version,title FROM research_candidates WHERE id=%s', (saved['candidate_id'],))
        self.assertEqual(result['candidate_id'], saved['candidate_id'])
        self.assertEqual(before, after)
        self.assertEqual(store.one('SELECT count(*) n FROM candidate_versions WHERE candidate_id=%s', (saved['candidate_id'],))['n'], 1)
        self.assertEqual(store.one("SELECT count(*) n FROM pipeline_queue WHERE role='fulltext'")['n'], 0)

    def test_provider_identity_reuse_and_readonly_relations(self):
        candidate = d.normalize_work('openalex', {'id': 'https://openalex.org/W99999', 'title': 'SYNTHETIC NO DOI'})
        first = d.save_work(self.task, 'openalex', candidate, self.receipt)
        second = d.save_work(self.task, 'openalex', candidate, self.receipt)
        self.assertEqual(first['candidate_id'], second['candidate_id'])
        d.save_relation(self.job['id'], first['candidate_id'], 'openalex', 'reference', {'id': 'https://openalex.org/W88888'}, self.receipt, {'field': 'referenced_works', 'index': 0})
        with patch.object(d, 'fetch_public', side_effect=AssertionError('GET must not request network')):
            result = d.relations(first['candidate_id'])
        self.assertIsNone(result['citation_count'])
        self.assertIsNone(result['code_url'])
        self.assertEqual(result['references'][0]['evidence']['source_url'], self.receipt['source_url'])
        self.assertEqual(result['references'][0]['target']['id'], 'https://openalex.org/W88888')

    def test_conflicting_arxiv_identity_not_bound_by_shared_doi(self):
        from rt_agent import monitor_store
        doi = '10.1234/conflict-' + store.identifier()
        original = {'kind': 'paper', 'url': 'https://arxiv.org/abs/2502.12345', 'title': 'SYNTHETIC',
                    'metadata': {'doi': doi, 'arxiv_id': '2502.12345'}}
        monitor_store.save_page(self.job, {'candidates': [original]})
        candidate = d.normalize_work('semantic_scholar', {'paperId': 'f' * 40, 'title': 'SYNTHETIC',
            'externalIds': {'DOI': doi, 'ArXiv': '2503.12345'}})
        result = d.save_work(self.task, 'semantic_scholar', candidate, self.receipt)
        self.assertIsNone(result['candidate_id'])
        self.assertEqual(result['state'], 'identity_conflict_needs_review')

    def test_old_version_doi_reuses_candidate_even_without_identifier_claims(self):
        from rt_agent import monitor_store
        doi = '10.1234/old-version-' + store.identifier()
        original = {'kind': 'paper', 'url': 'https://example.org/synthetic-' + store.identifier(), 'title': 'SYNTHETIC HISTORICAL',
                    'metadata': {'doi': doi, 'version': 'v1'}}
        saved = monitor_store.save_page(self.job, {'candidates': [original]})[0]
        store.one("UPDATE research_candidates SET metadata='{}'::jsonb WHERE id=%s RETURNING id", (saved['candidate_id'],))
        candidate = d.normalize_work('openalex', {'id': 'https://openalex.org/W456789', 'title': 'SYNTHETIC HISTORICAL', 'doi': doi})
        result = d.save_work(self.task, 'openalex', candidate, self.receipt)
        self.assertEqual(result['candidate_id'], saved['candidate_id'])
        self.assertEqual(store.one('SELECT metadata FROM research_candidates WHERE id=%s', (saved['candidate_id'],))['metadata'], {})

    def test_sufficient_local_results_never_enqueue_or_request(self):
        from rt_agent import topic_search
        count = store.one("SELECT count(*) n FROM pipeline_queue WHERE role='topic_discovery'")['n']
        with patch.object(topic_search, 'search', return_value={'total': 80}), patch.object(d, 'fetch_public', side_effect=AssertionError('unexpected network')):
            result = d.enqueue(query='synthetic topic', min_local_results=20)
        self.assertEqual(result['status'], 'local_sufficient')
        self.assertIsNone(result['job_id'])
        self.assertEqual(store.one("SELECT count(*) n FROM pipeline_queue WHERE role='topic_discovery'")['n'], count)

    def test_relations_and_search_share_strict_code_evidence_rule_without_rewriting_status(self):
        from rt_agent import monitor_store, topic_search
        from psycopg.types.json import Jsonb
        paper = {'kind': 'paper', 'url': 'https://example.org/code-fixture-' + store.identifier(),
                 'title': 'SYNTHETIC code evidence', 'metadata': {}}
        saved = monitor_store.save_page(self.job, {'candidates': [paper]})[0]
        readme = {'signal': 'arxiv_identifier', 'source_url': 'https://github.com/fixture/repo/blob/commit/README.md', 'quote': 'arxiv:2501.12345'}
        implementation = {'signal': 'implementation_file', 'source_url': 'https://github.com/fixture/repo/blob/commit/model.py', 'quote': 'class Model:'}
        cases = [('readme_only', 'official_implementation', [readme], False),
                 ('official', 'official_implementation', [readme, implementation], True),
                 ('reproduction', 'third_party_reproduction', [readme, implementation], True),
                 ('unverified', 'unverified_repository', [readme, implementation], False),
                 ('no_quote', 'official_implementation', [readme, dict(implementation, quote='')], False),
                 ('no_source', 'official_implementation', [readme, dict(implementation, source_url='')], False),
                 ('implementation_only', 'official_implementation', [implementation], False)]
        for name, status, evidence, expected in cases:
            store.one('''INSERT INTO paper_code_links(id,paper_key,repository_key,status,signals,evidence,job_id)
                VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING id''',
                (store.identifier(), saved['candidate_key'], 'github-name:fixture/' + name, status, Jsonb(evidence), Jsonb(evidence), self.job['id']))
        response = d.relations(saved['candidate_id'])
        actual = {(item['code_url'] or item['unverified_url']).rsplit('/', 1)[-1]: item for item in response['code']}
        for name, status, evidence, expected in cases:
            self.assertEqual(actual[name]['status'], status)
            self.assertEqual(actual[name]['verified'], expected)
            self.assertEqual(bool(actual[name]['code_url']), expected)
            self.assertEqual(bool(topic_search.verified_code_link({'repository_key': 'github-name:fixture/' + name, 'status': status, 'evidence': evidence})), expected)
        original = store.one('SELECT status,evidence FROM paper_code_links WHERE paper_key=%s AND repository_key=%s',
                             (saved['candidate_key'], 'github-name:fixture/readme_only'))
        self.assertEqual(original['status'], 'official_implementation')
        self.assertEqual(original['evidence'], [readme])


if __name__ == '__main__':
    unittest.main()
