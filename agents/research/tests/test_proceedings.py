"""Synthetic official-schema fixtures; live publisher proofs saved separately."""
import base64
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from rt_agent import proceedings as p


SOURCE={'provider':'pmlr','url':'https://proceedings.mlr.press/v9999/assets/bib/citeproc.yaml',
        'raw_sha256':'a'*64,'raw_path':'/SYNTHETIC/raw','fetched_at':'2026-11-03T00:00:00Z'}


def csl(identifier='synthetic25a',issued=None):
    return {'id':identifier,'title':'SYNTHETIC TEST Research','URL':'https://proceedings.mlr.press/v9999/'+identifier+'.html',
            'author':[{'given':'Jane','family':'Doe'}],'issued':issued or {'date-parts':[2025,10,6]},'volume':9999,
            'PDF':'https://proceedings.mlr.press/v9999/'+identifier+'.pdf','abstract':'Synthetic abstract only, not full paper.',
            'container-title':'SYNTHETIC Proceedings','DOI':'10.0000/synthetic'}


class ProceedingsTests(unittest.TestCase):
    def test_pmlr_flattened_and_standard_nested_dates_are_supported(self):
        raw=json.dumps([csl('first',{'date-parts':[2025,10,6]}),csl('second',{'date-parts':[[2025,10,7]]})]).encode()
        candidates,unparsed=p.parse_citeproc(raw,SOURCE)
        self.assertEqual(['2025-10-06','2025-10-07'],[c['metadata']['publication_date'] for c in candidates])
        self.assertFalse(unparsed)
        self.assertIsNone(candidates[0]['metadata']['first_submitted_at'])
        self.assertEqual('metadata_only',candidates[0]['metadata']['content_status'])
        self.assertFalse(candidates[0]['metadata']['fulltext_analyzed'])

    def test_pmlr_record_identifier_includes_volume(self):
        first=csl();second=dict(csl(),volume=8888)
        candidates,_=p.parse_citeproc(json.dumps([first,second]).encode(),SOURCE)
        self.assertNotEqual(candidates[0]['metadata']['source_identifier'],candidates[1]['metadata']['source_identifier'])

    def test_pdf_is_actual_metadata_url_not_guessed_download(self):
        candidates,_=p.parse_citeproc(json.dumps([csl()]).encode(),SOURCE)
        self.assertEqual(csl()['PDF'],candidates[0]['metadata']['pdf_url'])

    def test_unknown_date_is_not_replaced_by_arxiv_submission(self):
        raw=json.dumps([dict(csl(),issued={})]).encode()
        candidates,_=p.parse_citeproc(raw,SOURCE)
        self.assertIsNone(candidates[0]['metadata']['publication_date'])
        self.assertIsNone(candidates[0]['metadata']['first_submitted_at'])

    def test_author_mononym_and_identity_are_conservative(self):
        item=dict(csl(),author=[{'family':'Mausam'}])
        candidates,_=p.parse_citeproc(json.dumps([item]).encode(),SOURCE)
        self.assertEqual('Mausam',candidates[0]['metadata']['authors'][0]['name'])
        self.assertIn('not_person',candidates[0]['metadata']['author_identity_status'])

    def test_citeproc_yaml_cannot_instantiate_python_objects(self):
        with self.assertRaises(p.acquisition.AcquisitionError):
            p.parse_citeproc(b'!!python/object/apply:os.system ["SYNTHETIC"]',SOURCE)

    def test_acl_xml_preserves_nested_title_authors_abstract_and_doi(self):
        raw=b'''<collection id="2025.synthetic"><volume id="long"><meta><booktitle>SYNTHETIC Volume</booktitle><year>2025</year><month>July</month></meta>
        <paper id="1"><title>Research with <fixed-case>AI</fixed-case></title><author><first>Jane</first><last>Doe</last></author>
        <url>2025.synthetic-long.1</url><doi>10.0000/synthetic</doi><abstract>Synthetic abstract, not full text.</abstract></paper></volume></collection>'''
        candidates,unparsed=p.parse_acl_xml(raw,dict(SOURCE,provider='acl_anthology'))
        meta=candidates[0]['metadata']
        self.assertEqual('Research with AI',candidates[0]['title'])
        self.assertEqual('Jane Doe',meta['authors'][0]['name'])
        self.assertEqual('2025-07',meta['publication_date'])
        self.assertEqual('month',meta['publication_date_precision'])
        self.assertEqual('10.0000/synthetic',meta['doi'])
        self.assertFalse(unparsed)

    def test_acl_xml_external_entities_rejected(self):
        with self.assertRaises(p.acquisition.AcquisitionError):
            p.parse_acl_xml(b'<!DOCTYPE x [<!ENTITY x SYSTEM "file:///secret">]><collection>&x;</collection>',SOURCE)

    def test_current_acl_xml_comment_url_in_git_blob_without_url_child(self):
        raw=b'''<collection id="2025.synthetic"><volume id="1"><meta><booktitle>SYNTHETIC Workshop</booktitle><year>2025</year><publisher>SYNTHETIC Library</publisher></meta>
        <paper id="1"><!-- https://aclanthology.org/2025.synthetic-1.1/ --><title>Current schema with no URL child</title><author id="synthetic-person"><first>Jane</first><last>Doe</last></author><bibkey>doe-2025-synthetic</bibkey></paper></volume></collection>'''
        digest=hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()
        blob=json.dumps({'encoding':'base64','content':base64.b64encode(raw).decode(),'sha':digest}).encode()
        candidates,unparsed=p.parse_acl_xml(blob,dict(SOURCE,provider='acl_anthology'))
        self.assertFalse(unparsed)
        self.assertEqual('https://aclanthology.org/2025.synthetic-1.1/',candidates[0]['url'])
        self.assertEqual('2025.synthetic-1.1',candidates[0]['metadata']['acl_anthology_id'])
        self.assertEqual('SYNTHETIC Library',candidates[0]['metadata']['publisher'])
        self.assertIsNone(candidates[0]['metadata']['first_submitted_at'])
        self.assertEqual('not_present_in_export',candidates[0]['metadata']['abstract_status'])

    def test_bibtex_frontmatter_is_not_counted_as_research_paper(self):
        raw=b'''@proceedings{2025.synthetic.0,title={Synthetic Volume},year={2025},url={https://aclanthology.org/2025.synthetic.0/}}
        @inproceedings{2025.synthetic.1,title={Synthetic Research},author={Doe, Jane and Smith, Alpha},year={2025},month={July},
        booktitle={Synthetic Volume},url={https://aclanthology.org/2025.synthetic.1/},doi={10.0000/synthetic},abstract={Metadata only}}'''
        candidates,unparsed=p.parse_bib(raw,dict(SOURCE,provider='acl_anthology'))
        self.assertEqual(1,len(candidates))
        self.assertEqual(2,len(candidates[0]['metadata']['authors']))
        self.assertEqual('2025-07',candidates[0]['metadata']['publication_date'])
        self.assertFalse(unparsed)

    def test_partial_boundary_month_is_not_silently_excluded(self):
        scope={'target_start':'2024-11-03','target_end':'2026-11-02'}
        self.assertEqual('partial_date_boundary_requires_review',p._membership({'publication_date':'2024-11'},scope))
        self.assertEqual('outside_scope',p._membership({'publication_date':'2024-10'},scope))
        self.assertEqual('in_window',p._membership({'publication_date':'2025-07'},scope))
        self.assertEqual('unknown_date_needs_review',p._membership({},scope))

    def test_untrusted_xml_repository_is_rejected(self):
        with self.assertRaises(p.acquisition.AcquisitionError):
            p._valid_url('https://raw.githubusercontent.com/not-official/project/main/data.xml','acl_anthology',xml=True)

    def test_official_manifest_uses_real_links_not_invented_volume_ids(self):
        html=b'<ul><li><a href="/v9999/">Volume9999</a> SYNTHETIC Workshop2025</li><li><a href="/v8888/">Volume8888</a> Workshop2023</li></ul>'
        with patch.object(p.acquisition,'fetch',return_value={'body':html,'url':p.PMLR,'raw_sha256':'a'*64,'raw_path':'/SYNTHETIC'}):
            volumes,coverage=p._manifest({'years':[2025]},'pmlr')
        self.assertEqual([{'url':'https://proceedings.mlr.press/v9999/','format':'volume'}],volumes)
        self.assertEqual('official_page_links',coverage['manifest_basis'])

    def test_acl_git_tree_manifest_and_truncation_are_explicit(self):
        manifest='https://api.github.com/repos/acl-org/acl-anthology/git/trees/'+'a'*40
        blob='https://api.github.com/repos/acl-org/acl-anthology/git/blobs/'+'b'*40
        tree={'sha':'a'*40,'truncated':False,'tree':[{'path':'2025.synthetic.xml','type':'blob','url':blob,'sha':'b'*40},
              {'path':'2023.synthetic.xml','type':'blob','url':blob,'sha':'b'*40}]}
        response={'url':manifest,'body':json.dumps(tree).encode(),'raw_sha256':'c'*64,'raw_path':'/SYNTHETIC'}
        with patch.object(p.acquisition,'fetch',return_value=response):
            volumes,coverage=p._manifest({'years':[2025],'xml_manifest_url':manifest},'acl_anthology')
        self.assertEqual(1,len(volumes))
        self.assertEqual(blob,volumes[0]['url'])
        self.assertEqual('official_untruncated_git_tree',coverage['manifest_basis'])
        tree['truncated']=True;response['body']=json.dumps(tree).encode()
        with patch.object(p.acquisition,'fetch',return_value=response),self.assertRaises(p.acquisition.AcquisitionError) as caught:
            p._manifest({'years':[2025],'xml_manifest_url':manifest},'acl_anthology')
        self.assertEqual('proceedings_manifest_truncated',caught.exception.code)

    def test_batch_is_not_task_cap_and_resume_does_not_refetch(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'raw').mkdir()
            volume='https://proceedings.mlr.press/v9999/'
            html=b'<html><head><meta name="description" content="Published as Volume9999 by PMLR on 06 October 2025"></head><body><a href="./assets/bib/citeproc.yaml">citeproc</a></body></html>'
            raw=json.dumps([csl('first'),csl('second'),csl('third')]).encode()
            def fetch(url,*args):
                body=html if url==volume else raw
                digest=hashlib.sha256(body).hexdigest();path=root/'raw'/digest;path.write_bytes(body)
                return {'url':url,'body':body,'raw_sha256':digest,'raw_path':str(path),'fetched_at':'2026-11-03T00:00:00Z'}
            scope={'provider':'pmlr','volume_url':volume,'years':[2025]}
            with patch.object(p.acquisition,'data_dir',return_value=root),patch.object(p.acquisition,'fetch',side_effect=fetch):
                first=p.discover(scope,limit=2)
            self.assertEqual(2,len(first['candidates']))
            self.assertFalse(first['exhausted'])
            self.assertNotIn('assets',first['cursor'])
            with patch.object(p.acquisition,'data_dir',return_value=root),patch.object(p.acquisition,'fetch',side_effect=AssertionError('must reuse frozen metadata snapshot')):
                second=p.discover(scope,first['cursor'],limit=2)
            self.assertEqual(1,len(second['candidates']))
            self.assertTrue(second['exhausted'])
            self.assertEqual(3,second['coverage']['source_document_paper_count'])
            self.assertFalse(second['coverage']['whole_provider_history_complete'])

    def test_acl_missing_bib_abstract_enriched_from_actual_volume_html(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'raw').mkdir()
            volume='https://aclanthology.org/volumes/2025.synthetic-long/'
            html=b'''<a href="/volumes/2025.synthetic-long.bib">bib (full)</a><div class="d-sm-flex"><a href="https://aclanthology.org/2025.synthetic-long.1.pdf">pdf</a>
                <a data-bs-target="#abstract-one">abs</a><strong><a href="/2025.synthetic-long.1/">Paper</a></strong></div>
                <div id="abstract-one">SYNTHETIC publisher abstract only, not full paper.</div>'''
            raw=b'''@inproceedings{2025.synthetic-long.1,title={{AI} Research},author={Doe, Jane},year={2025},month={July},url={https://aclanthology.org/2025.synthetic-long.1/}}'''
            def fetch(url,*args):
                body=html if url==volume else raw
                digest=hashlib.sha256(body).hexdigest();path=root/'raw'/digest;path.write_bytes(body)
                return {'url':url,'body':body,'raw_sha256':digest,'raw_path':str(path),'fetched_at':'2026-11-03T00:00:00Z'}
            with patch.object(p.acquisition,'data_dir',return_value=root),patch.object(p.acquisition,'fetch',side_effect=fetch):
                result=p.discover({'provider':'acl_anthology','volume_url':volume,'years':[2025]})
            candidate=result['candidates'][0]
            self.assertEqual('AI Research',candidate['title'])
            self.assertIn('abstract only',candidate['metadata']['abstract'])
            self.assertEqual('abstract-one',candidate['metadata']['abstract_source_locator']['element_id'])
            self.assertTrue(candidate['metadata']['pdf_url'].endswith('.pdf'))
            self.assertFalse(candidate['metadata']['fulltext_analyzed'])


if __name__=='__main__':
    unittest.main()
