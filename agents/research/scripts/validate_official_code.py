"""Actual Transformer author-code cross-link verification, no project execution.

Reads an already-acquired exact-version HTML asset and official GitHub API
README at an immutable commit through unmodified PyGithub objects + safe fetch.
The result is append-only and never upgrades an absent citation into proof.
"""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from rt_agent import acquisition, github_monitor as gm, store


def main():
    report = {'checked_at': datetime.now(timezone.utc).isoformat(), 'synthetic': False,
              'validation_type': 'actual_author_declared_code_cross_link', 'component': gm.COMPONENT,
              'project_code_executed': False, 'paper_arxiv_id': '1706.03762v7',
              'repository_url': 'https://github.com/tensorflow/tensor2tensor'}
    try:
        paper = store.one("""SELECT a.id AS artifact_id,v.id AS version_id,v.document
            FROM research_artifacts a JOIN artifact_versions v ON a.current_version=v.id
            WHERE a.artifact_key='arxiv:1706.03762'""")
        if not paper:
            raise ValueError('Previously acquired Transformer paper is missing')
        doc = paper['document']
        raw_path = Path(doc.get('raw_path', '')).resolve()
        if not raw_path.is_relative_to((ROOT / 'data/raw').resolve()) or not raw_path.is_file():
            raise ValueError('Previously acquired exact-version paper HTML raw file is unavailable')
        raw = raw_path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != doc.get('raw_sha256'):
            raise ValueError('Paper raw SHA256 mismatch')
        paper_url = 'https://arxiv.org/html/1706.03762v7'
        parsed = acquisition.parse_html(raw, paper_url, paper=True)
        links = [link for link in parsed['links'] if link['url'].rstrip('/') == report['repository_url']]
        report['paper'] = {'artifact_id': paper['artifact_id'], 'version_id': paper['version_id'],
                           'source_url': paper_url, 'raw_sha256': doc['raw_sha256'], 'code_links': links}
        if not links:
            raise ValueError('Actual paper body does not contain the proposed code link')
        requester = gm.SafeRequester(100)
        headers, raw_repo = requester.requestJsonAndCheck('GET', '/repos/tensorflow/tensor2tensor')
        repository = gm._repo(requester, raw_repo)
        head = repository.get_commits(sha=repository.default_branch).get_page(0)[0]
        commit_sha = gm._returned_data(head)['sha']
        readme = repository.get_readme(ref=commit_sha)
        file_payload = gm._returned_data(readme)
        text = readme.decoded_content.decode('utf-8')
        path = file_payload['path']
        file_url = report['repository_url'] + '/blob/' + commit_sha + '/' + path
        repository_document = {'source_url': report['repository_url'], 'metadata': {'repository_id': raw_repo['id'],
                'commit_sha': commit_sha, 'owner_name': raw_repo['full_name']},
                'sections': [{'heading': path, 'text': text, 'locator': {'type': 'code', 'path': path,
                              'commit_sha': commit_sha, 'source_url': file_url, 'line_start': 1, 'line_end': len(text.splitlines())}}]}
        paper_metadata = {**doc.get('metadata', {}), 'arxiv_id': report['paper_arxiv_id'],
                          'source_url': paper_url, 'code_links': links, 'links': []}
        relations = gm.associate(repository_document, paper_metadata)
        for relation in relations:
            for signal in relation['signals']:
                if signal.get('signal') in ('arxiv_identifier', 'doi'):
                    start = text.find(signal['quote'])
                    if start >= 0:
                        signal['source_url'] = file_url
                        signal['locator']['line_start'] = text[:start].count('\n') + 1
                        signal['locator']['line_end'] = signal['locator']['line_start'] + signal['quote'].count('\n')
        report['repository'] = {'repository_id': raw_repo['id'], 'full_name': raw_repo['full_name'],
                                 'commit_sha': commit_sha, 'readme_path': path, 'readme_blob_sha': file_payload['sha'],
                                 'readme_source_url': file_url, 'archived': raw_repo.get('archived'),
                                 'readme_sha256': hashlib.sha256(text.encode()).hexdigest()}
        report['relations'] = relations
        report['raw_responses'] = requester.responses
        report['official_code_supported'] = any(relation['classification'] == 'official_implementation' for relation in relations)
        report['boundary'] = 'Author-declared code correspondence corroborated by repository citation; no independent reproduction, personal identity or enterprise IP inference.'
    except Exception as exc:
        report['failure'] = {'code': getattr(exc, 'code', type(exc).__name__), 'message': str(exc),
                             'retry_after': getattr(exc, 'retry_after', None)}
        report['official_code_supported'] = False
    destination = ROOT / 'data/acceptance' / ('official-code-live-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    with destination.open('x', encoding='utf-8') as target:
        json.dump(report, target, ensure_ascii=False, indent=2)
    print(str(destination), flush=True)
    print(json.dumps({'official_code_supported': report['official_code_supported'], 'failure': report.get('failure'),
                      'repository': report.get('repository'), 'relations': report.get('relations')}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
