"""Strict URL identity does not establish implementation or official status."""
import copy,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from rt_agent import github_monitor as gm,repository_code_links as links


class RepositoryPathTests(unittest.TestCase):
    def paper(self,url,context='Our code is available at this repository.',locator=None):
        return {'artifact_key':'arxiv:2601.12345','source_url':'https://arxiv.org/abs/2601.12345v1',
          'metadata':{'arxiv_id':'2601.12345v1'},'sections':[],
          'links':[{'url':url,'context':context,'locator':locator or {'section':'Method'}}]}
    def repository(self,readme='',code=False):
        sha='a'*40;sections=[{'heading':'README.md','text':readme,'locator':{'path':'README.md','commit_sha':sha}}]
        if code:sections.append({'heading':'model.py','text':'class Encoder:\n    pass\n','locator':{'path':'model.py','commit_sha':sha}})
        return {'source_url':'https://github.com/Owner/Repo','metadata':{'commit_sha':sha},'sections':sections,'coverage':{}}
    def test_subpath_fragment_and_clone_identity_preserves_original_source(self):
        for url in ['https://github.com/Owner/Repo/tree/main/src?tab=readme#method','http://www.github.com/Owner/Repo.git/','https://github.com/Owner/Repo/blob/main/model.py']:
            with self.subTest(url=url):
                paper=self.paper(url);original=copy.deepcopy(paper);meta=links.paper_metadata(paper);link=meta['code_links'][0]
                self.assertEqual('https://github.com/Owner/Repo',link['url']);self.assertEqual(url,link['original_url'])
                self.assertEqual(url,link['locator']['original_link_url']);self.assertEqual(original,paper)
    def test_wrong_host_credentials_ports_controls_and_ambiguous_paths_rejected(self):
        for url in ['https://github.com.evil.test/Owner/Repo','https://github.com@evil.test/Owner/Repo','https://evil@github.com/Owner/Repo','ftp://github.com/Owner/Repo','https://github.com:444/Owner/Repo','https://github.com/Owner','https://github.com/Owner/../Repo','https://github.com/Owner/Repo/tree/../other','https://github.com/Owner/Repo%2Fother','https://github.com/Owner//Repo','https://github.com/topics/Repo','https://github.com/Owner/Repo\n','https://github.com/Owner/Repo'+chr(92)+'evil']:
            with self.subTest(url=url):self.assertIsNone(links.canonical_repository_link(url))
    def test_nested_bibliography_url_classifies_reference_without_repository_claim(self):
        paper=self.paper('https://github.com/Owner/Repo/tree/main','Reference software',{'element_id':'bib.bib20'})
        relation=gm.associate(self.repository(),links.paper_metadata(paper))[0]
        self.assertEqual('bibliographic_reference',relation['classification']);self.assertFalse(relation['official_implementation'])
        signal=next(s for s in relation['evidence'] if s['signal']=='paper_explicit_repository_link')
        self.assertEqual(paper['links'][0]['url'],signal['locator']['original_link_url'])
    def test_numbered_pdf_reference_uses_original_subpath_url(self):
        url='https://github.com/Owner/Repo/tree/main';paper=self.paper(url,'[20] '+url,{'type':'pdf','page':5})
        self.assertEqual('bibliographic_reference',gm.associate(self.repository(),links.paper_metadata(paper))[0]['classification'])
    def test_subpath_and_author_code_declaration_alone_stay_unverified(self):
        paper=self.paper('https://github.com/Owner/Repo/tree/main')
        self.assertEqual('unverified_repository',gm.associate(self.repository(),links.paper_metadata(paper))[0]['classification'])
        self.assertEqual('unverified_repository',gm.associate(self.repository(code=True),links.paper_metadata(paper))[0]['classification'])
    def test_original_fixed_code_and_reciprocal_gates_still_required(self):
        meta=links.paper_metadata(self.paper('https://github.com/Owner/Repo/tree/main'))
        no_code=gm.associate(self.repository('arXiv:2601.12345'),meta)[0]
        self.assertEqual('unverified_repository',no_code['classification'])
        verified=gm.associate(self.repository('arXiv:2601.12345',code=True),meta)[0]
        self.assertEqual('official_implementation',verified['classification']);self.assertEqual(1,verified['implementation_files_verified'])
    def test_publisher_feedback_subpath_remains_infrastructure(self):
        paper=self.paper('https://github.com/arxiv/html_feedback/issues/new?title=paper','Report HTML conversion errors',{})
        doc={'source_url':'https://github.com/arxiv/html_feedback','sections':[],'metadata':{},'coverage':{}}
        self.assertEqual('publisher_infrastructure_link',gm.associate(doc,links.paper_metadata(paper))[0]['classification'])

if __name__=='__main__':unittest.main()
