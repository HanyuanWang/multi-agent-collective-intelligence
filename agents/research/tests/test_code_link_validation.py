"""Meaningful negative cases: README promises and prompts are not implementation."""
import copy,hashlib,json
from pathlib import Path
import sys,unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT),str(ROOT/'scripts')]
from rt_agent import code_link_validation as check,github_monitor as gm
from import_code_link_source_bundle import validate_bundle
from rt_agent.repository_code_links import paper_metadata


def document():
    sha='a'*40;url='https://github.com/example/project'
    return {'source_url':url,'metadata':{'commit_sha':sha},'files':{'README.md':'r','model.py':'m'},
      'coverage':{'tree_truncated':False},'sections':[
        {'heading':'README.md','text':'Implementation for https://arxiv.org/abs/2601.12345','locator':{'path':'README.md','commit_sha':sha}},
        {'heading':'model.py','text':'class Method:\n    def run(self, x):\n        return x\n',
          'locator':{'path':'model.py','commit_sha':sha,'source_url':url+'/blob/'+sha+'/model.py'}}]}


def paper():return {'arxiv_id':'2601.12345','source_url':'https://arxiv.org/abs/2601.12345',
   'links':[{'url':'https://github.com/example/project','context':'Our code is available here.','locator':{'page':3}}]}


class CodeLinkEvidenceTests(unittest.TestCase):
    def test_pdf_numbered_url_is_a_reference_and_survey_example_is_not_own_code(self):
        url='https://github.com/example/project'
        self.assertEqual('bibliographic_reference',check.reference_kind({'url':url,'context':'[20] '+url+'\n[21] other'}))
        self.assertEqual('reference_implementation',check.reference_kind({'url':url,'context':'Here are examples and implementations of the introduced standard algorithms.'}))
    def test_pdf_wrapped_owner_url_is_derived_with_original_evidence_preserved(self):
        original='https://github.com/Jinyoung-'
        doc={'source_url':'https://arxiv.org/pdf/2609.13531v2','links':[{'url':original}],
          'sections':[{'text':'Code is available at https://github.com/Jinyoung-\nJeong/attention-shock-capturing.',
            'locator':{'type':'pdf','page':20}}]}
        links=paper_metadata(doc)['code_links']
        self.assertEqual(original,links[0]['url'])
        self.assertEqual('https://github.com/Jinyoung-Jeong/attention-shock-capturing',links[1]['url'])
        self.assertIn('\n',links[1]['locator']['raw_wrapped_url'])
    def test_mutual_links_without_read_implementation_are_unverified(self):
        doc=document();doc['sections']=doc['sections'][:1]
        self.assertEqual('unverified_repository',gm.associate(doc,paper())[0]['classification'])
    def test_real_pinned_python_with_mutual_sources_is_official_but_not_reproduced(self):
        item=gm.associate(document(),paper())[0]
        self.assertEqual('official_implementation',item['classification'])
        source=next(s for s in item['evidence'] if s['signal']=='implementation_file')
        self.assertFalse(source['code_executed']);self.assertEqual('a'*40,source['locator']['commit_sha'])
        self.assertEqual(64,len(source['raw_sha256']))
    def test_comment_only_or_syntax_invalid_python_does_not_prove_implementation(self):
        for text in ('# class Method: pass\n','def broken(:\n'):
            doc=document();doc['sections'][1]['text']=text
            self.assertEqual([],check.implementation_signals(doc))
    def test_wrong_commit_or_url_cannot_support_implementation(self):
        for change in ({'commit_sha':'b'*40},{'source_url':'https://github.com/attacker/repo/blob/'+'a'*40+'/model.py'}):
            doc=document();doc['sections'][1]['locator'].update(change)
            self.assertEqual([],check.implementation_signals(doc))
    def test_markdown_code_fence_is_not_an_implementation_file(self):
        doc=document();doc['sections'][1]['heading']='README.md';doc['sections'][1]['locator']['path']='README.md'
        self.assertEqual([],check.implementation_signals(doc))
    def test_prompt_only_scope_beats_mutual_links_and_helper_code(self):
        doc=document();doc['sections'][0]['text']+='\nThis repository contains prompt templates only.'
        item=gm.associate(doc,paper())[0]
        self.assertEqual('prompt_only_repository',item['classification']);self.assertFalse(item['official_implementation'])
    def test_readme_only_observed_tree_is_reported_without_claiming_all_branches(self):
        doc=document();doc['files']={'README.md':'r'};doc['sections']=doc['sections'][:1]
        self.assertEqual('implementation_not_present_at_observed_commit',gm.associate(doc,paper())[0]['classification'])
        doc['coverage']['tree_truncated']=True
        self.assertEqual('unverified_repository',gm.associate(doc,paper())[0]['classification'])
    def test_reference_to_external_library_is_not_paper_official_implementation(self):
        p=paper();p['links'][0]['locator']={'element_id':'bib.bib15'}
        item=gm.associate(document(),p)[0]
        self.assertEqual('bibliographic_reference',item['classification']);self.assertFalse(item['official_implementation'])
    def test_actual_connector_blob_commit_tree_proof_rejects_tampering(self):
        receipt=ROOT/'data/acceptance/code-connector-fixed-sha-20261104022701Z.json'
        bundle=json.loads(receipt.read_text('utf-8'))['bundles'][0]
        snap=validate_bundle(bundle)
        self.assertEqual(3,len(snap['documents']))
        bad=copy.deepcopy(bundle);bad['documents'][1]['result']['content']+='\n# changed'
        with self.assertRaisesRegex(ValueError,'Git blob hash'):validate_bundle(bad)
        bad=copy.deepcopy(bundle);bad['tree_response']['data']['sha']='b'*40
        with self.assertRaisesRegex(ValueError,'Commit/tree'):validate_bundle(bad)

if __name__=='__main__':unittest.main()
