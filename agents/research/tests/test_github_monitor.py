"""Synthetic API fixtures test PyGithub integration, not fabricated live changes."""
import copy
import base64
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from rt_agent import github_monitor as gm


def response(payload, link=''):
    return {'body': json.dumps(payload).encode(), 'headers': {'link': link},
            'url': 'https://api.github.com/repos/example/project', 'raw_sha256': 'synthetic',
            'raw_path': 'SYNTHETIC_TEST', 'fetched_at': '2026-01-01T00:00:00Z'}


def repo():
    return {'id': 77, 'name': 'project', 'full_name': 'example/project', 'html_url': 'https://github.com/example/project',
            'url': 'https://api.github.com/repos/example/project', 'default_branch': 'main', 'archived': False,
            'owner': {'login': 'example', 'id': 9, 'type': 'Organization'}}


def snapshot():
    return {'repository_id': 77, 'source_url': 'https://github.com/example/project', 'full_name': 'example/project',
            'commit_sha': 'a' * 40, 'documentation': {'README.md': 'r1'}, 'benchmarks': {'eval/results.json': 'b1'},
            'code': {'model.py': 'm1'}, 'releases': {'1': {'id': 1, 'tag_name': 'v1', 'body': 'initial', 'name': 'v1'}},
            'tags': {'v1': {'name': 'v1', 'commit_sha': 'a' * 40}}, 'archived': False, 'coverage': {'tree_truncated': False}}


def pinned_implementation(doc):
    doc['metadata']={'commit_sha':'a'*40}
    doc['sections'].append({'heading':'model.py','text':'class ResearchModel:\n    def forward(self, x):\n        return x + 1\n',
      'locator':{'path':'model.py','commit_sha':'a'*40,
        'source_url':doc['source_url']+'/blob/'+'a'*40+'/model.py'}})
    return doc


class GitHubMonitorTests(unittest.TestCase):
    def test_native_repository_selects_implementation_alongside_documents(self):
        snap=snapshot();snap['code']={'model.py':'m1','tests/test_model.py':'m2','examples/demo.py':'m3'}
        state={'repository':'example/project','phase':'tags','repo_raw':repo(),'snapshot':snap}
        with patch.object(gm.acquisition,'fetch',return_value=response([])):
            result=gm.check_repository({'url':snap['source_url']},state)
        self.assertEqual(['README.md','model.py'],result['cursor']['document_paths'])
        self.assertEqual(['model.py'],result['snapshot']['coverage']['implementation_paths_selected'])

    def test_native_file_content_must_match_pinned_tree_blob_and_commit(self):
        text=b'class Model:\n    pass\n';sha=hashlib.sha1(b'blob '+str(len(text)).encode()+b'\0'+text).hexdigest()
        snap=snapshot();snap.update(files={'model.py':sha},documents={})
        state={'repository':'example/project','phase':'documents','repo_raw':repo(),'snapshot':snap,
          'document_paths':['model.py'],'document_index':0}
        payload={'path':'model.py','encoding':'base64','content':base64.b64encode(text).decode(),'sha':sha,'size':len(text)}
        with patch.object(gm.acquisition,'fetch',return_value=response(payload)) as fetch:
            result=gm.check_repository({'url':snap['source_url']},state)
        self.assertTrue(result['exhausted']);self.assertIn('ref='+'a'*40,fetch.call_args.args[0])
        self.assertEqual(sha,result['snapshot']['documents']['model.py']['blob_sha'])
        payload['sha']='b'*40
        with patch.object(gm.acquisition,'fetch',return_value=response(payload)):
            with self.assertRaises(gm.acquisition.AcquisitionError):gm.check_repository({'url':snap['source_url']},state)

    def test_safe_requester_never_writes_or_leaves_official_api(self):
        requester = gm.SafeRequester()
        for verb, url in [('POST', '/repos/a/b'), ('GET', 'http://api.github.com/repos/a/b'),
                          ('GET', 'https://evil.example/repos/a/b'), ('GET', 'https://api.github.com/user')]:
            with self.assertRaises(gm.acquisition.AcquisitionError):
                requester.requestJsonAndCheck(verb, url)

    def test_search_uses_pygithub_and_preserves_all_returned_matches(self):
        rows = [{**repo(), 'id': i, 'full_name': f'example/project{i}', 'html_url': f'https://github.com/example/project{i}'} for i in range(3)]
        with patch.object(gm.acquisition, 'fetch', return_value=response({'total_count': 3, 'incomplete_results': False, 'items': rows})) as fetch:
            page = gm.discover_search({'query': 'language model'}, {}, 3)
        self.assertEqual(3, len(page['candidates']))
        self.assertTrue(page['exhausted'])
        self.assertFalse(page['coverage']['model_filter_applied'])
        self.assertIn('per_page=3', fetch.call_args.args[0])

    def test_search_cap_and_incomplete_results_never_claim_exhaustion(self):
        with patch.object(gm.acquisition, 'fetch', return_value=response({'total_count': 5000, 'incomplete_results': True, 'items': [repo()]})):
            page = gm.discover_search({'query': 'language model'})
        self.assertFalse(page['exhausted'])
        self.assertTrue(page['coverage']['needs_partition'])

    def test_organization_pagination_returns_each_repo_with_pending_identity(self):
        with patch.object(gm.acquisition, 'fetch', return_value=response([repo()], '<https://api.github.com/orgs/example/repos?page=2>; rel="next"')):
            page = gm.discover_organization({'organization': 'example'}, {}, 100)
        self.assertFalse(page['exhausted'])
        self.assertEqual(1, page['cursor']['page'])
        self.assertEqual('pending_review', page['candidates'][0]['metadata']['official_status'])

    def test_initial_observation_does_not_fabricate_new_releases(self):
        events = gm.compare_snapshots(None, snapshot())
        self.assertEqual(['initial_observation'], [event['event_type'] for event in events])
        self.assertTrue(events[0]['payload']['baseline_only'])

    def test_unchanged_snapshot_has_no_event(self):
        self.assertEqual([], gm.compare_snapshots(snapshot(), copy.deepcopy(snapshot())))

    def test_truncated_tree_does_not_prove_deleted_code(self):
        before, after = snapshot(), snapshot()
        after['coverage']['tree_truncated'] = True
        after['code'] = {}
        self.assertFalse(any(e['event_type'] == 'code_asset_changed' for e in gm.compare_snapshots(before, after)))

    def test_tag_removal_requires_both_history_windows_complete(self):
        before, after = snapshot(), snapshot()
        after['tags'] = {}
        self.assertFalse(any(e['event_type'] == 'tag_removed' for e in gm.compare_snapshots(before, after)))
        before['coverage']['tag_history_complete'] = after['coverage']['tag_history_complete'] = True
        self.assertTrue(any(e['event_type'] == 'tag_removed' for e in gm.compare_snapshots(before, after)))

    def test_release_tag_doc_benchmark_commit_changes_keep_original_evidence(self):
        before, after = snapshot(), snapshot()
        after['commit_sha'] = 'b' * 40
        after['commits'] = [{'sha': after['commit_sha'], 'message': 'SYNTHETIC TEST: improve benchmark'}]
        after['tags']['v1']['commit_sha'] = after['commit_sha']
        after['releases']['2'] = {'id': 2, 'tag_name': 'v2', 'body': 'SYNTHETIC TEST release notes', 'name': 'v2', 'html_url': after['source_url'] + '/releases/v2'}
        after['documentation']['README.md'] = 'r2'
        after['benchmarks']['eval/results.json'] = 'b2'
        after['code']['model.py'] = 'm2'
        events = gm.compare_snapshots(before, after)
        self.assertEqual({'default_branch_commit_changed', 'tag_retargeted', 'release_published',
                          'technical_document_changed', 'benchmark_asset_changed', 'code_asset_changed'}, {e['event_type'] for e in events})
        release = next(e for e in events if e['event_type'] == 'release_published')
        self.assertIn('SYNTHETIC TEST release notes', release['evidence']['quote'])
        self.assertEqual('v2', release['version'])

    def test_monitor_resumes_release_pages_without_refetching_metadata(self):
        state = {'repository': 'example/project', 'phase': 'releases', 'repo_raw': repo(),
                 'snapshot': {**snapshot(), 'raw_responses': []}}
        rows = [{'id': 10, 'tag_name': 'v10', 'body': 'SYNTHETIC TEST', 'url': 'https://api.github.com/repos/example/project/releases/10'}]
        with patch.object(gm.acquisition, 'fetch', return_value=response(rows, '<https://api.github.com/repos/example/project/releases?page=2>; rel="next"')) as fetch:
            first = gm.check_repository({'url': 'https://github.com/example/project'}, state)
        self.assertEqual('releases', first['cursor']['phase'])
        self.assertEqual(1, first['cursor']['releases_page'])
        self.assertFalse(first['exhausted'])
        self.assertFalse(first['snapshot']['coverage'].get('release_history_complete', False))
        self.assertIn('/releases?', fetch.call_args.args[0])
        with patch.object(gm.acquisition, 'fetch', return_value=response([])) as fetch:
            second = gm.check_repository({'url': 'https://github.com/example/project'}, first['cursor'])
        self.assertEqual('tags', second['cursor']['phase'])
        self.assertTrue(second['snapshot']['coverage']['release_history_complete'])
        self.assertIn('page=2', fetch.call_args.args[0])

    def test_repository_identity_is_stable_and_cannot_compare_different_repos(self):
        after = snapshot()
        after['repository_id'] = 88
        with self.assertRaises(ValueError):
            gm.compare_snapshots(snapshot(), after)

    def test_paper_citation_does_not_prove_official_implementation(self):
        doc = {'source_url': 'https://github.com/example/project', 'sections': [{'heading': 'README.md',
               'text': 'Paper https://arxiv.org/abs/2601.12345 uses our baseline.', 'locator': {'path': 'README.md', 'commit_sha': 'a' * 40}}]}
        relations = gm.associate(doc, {'arxiv_id': '2601.12345v2', 'source_url': 'https://arxiv.org/abs/2601.12345v2'})
        self.assertEqual('unverified_repository', relations[0]['classification'])
        self.assertFalse(relations[0]['official_implementation'])

    def test_partial_identifier_substring_is_not_matching_paper(self):
        doc = {'source_url': 'https://github.com/example/project', 'sections': [{'heading': 'README.md',
               'text': 'Paper https://arxiv.org/abs/2601.123456 DOI:10.1234/example-other', 'locator': {}}]}
        self.assertEqual([], gm.associate(doc, {'arxiv_id': '2601.12345', 'doi': '10.1234/example'}))

    def test_mutual_explicit_own_code_link_is_source_supported_not_reproduction(self):
        doc = {'source_url': 'https://github.com/example/project', 'sections': [{'heading': 'CITATION.cff',
               'text': 'doi: 10.1234/example.test', 'locator': {'path': 'CITATION.cff'}}]}
        paper = {'doi': '10.1234/example.test', 'source_url': 'https://arxiv.org/abs/2601.12345',
                 'code_links': [{'url': doc['source_url'], 'context': 'Our code is available at this repository.', 'locator': {'page': 1}}]}
        pinned_implementation(doc)
        relation = gm.associate(doc, paper)[0]
        self.assertEqual('official_implementation', relation['classification'])
        self.assertEqual('source_supported', relation['status'])
        self.assertEqual(3, len(relation['evidence']))
        self.assertEqual('implementation_file',relation['evidence'][-1]['signal'])

    def test_explicit_unofficial_readme_remains_third_party_even_if_linked(self):
        doc = {'source_url': 'https://github.com/example/project', 'sections': [{'heading': 'README.md',
               'text': 'Unofficial reimplementation of https://arxiv.org/abs/2601.12345', 'locator': {}}]}
        paper = {'arxiv_id': '2601.12345', 'links': [{'url': doc['source_url'], 'text': 'Our code'}]}
        pinned_implementation(doc)
        relation = gm.associate(doc, paper)[0]
        self.assertEqual('third_party_reproduction', relation['classification'])
        self.assertFalse(relation['official_implementation'])

    def test_author_declared_training_code_grammar_requires_repository_citation(self):
        context = 'The code we used to train and evaluate our models is available at https://github.com/tensorflow/tensor2tensor .'
        doc = {'source_url': 'https://github.com/tensorflow/tensor2tensor', 'sections': [{'heading': 'README.md',
               'text': 'Transformer: https://arxiv.org/abs/1706.03762', 'locator': {'path': 'README.md'}}]}
        paper = {'arxiv_id': '1706.03762v7', 'source_url': 'https://arxiv.org/abs/1706.03762v7',
                 'code_links': [{'url': doc['source_url'], 'context': context, 'locator': {'section': 'Introduction'}}]}
        pinned_implementation(doc)
        relation = gm.associate(doc, paper)[0]
        self.assertEqual('official_implementation', relation['classification'])
        self.assertTrue(relation['official_implementation'])
        doc['sections'][0]['text'] = 'A neural network library without this paper identifier.'
        relation = gm.associate(doc, paper)[0]
        self.assertEqual('unverified_repository', relation['classification'])
        self.assertFalse(relation['official_implementation'])


if __name__ == '__main__':
    unittest.main()
