"""Isolated API contract/privacy checks; no production database or lifespan."""
import importlib.util
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock

BASE=Path(__file__).resolve().parents[1]
PROJECT=Path(r'D:\YanXu\investment-agent\research-technology')
sys.path[:0]=[str(PROJECT/'.vendor'),str(PROJECT.parent/'.local-deps')]
from fastapi import FastAPI
from fastapi.testclient import TestClient

package=types.ModuleType('preanalysis_contract');package.__path__=[]
backend=types.ModuleType('preanalysis_contract.preanalysis')
backend.status=Mock();backend.list_records=Mock();backend.detail=Mock()
backend.list_batches=Mock()
sys.modules[package.__name__]=package;sys.modules[backend.__name__]=backend
spec=importlib.util.spec_from_file_location('preanalysis_contract.api',BASE/'rt_agent/preanalysis_api.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
app=FastAPI();app.include_router(module.router)

class PublicProjectionTests(unittest.TestCase):
    def setUp(self):
        for mock in [backend.status,backend.list_records,backend.detail,backend.list_batches]:mock.reset_mock()
        backend.status.return_value={'available':True,'batch':{'id':'batch-1','analyzer_version':'v1','manifest':{'raw_path':'D:/private/secret.env'},'scope':{'start_date':'2024-11-03','private_path':'D:/private'}},'records':3,'total':4,'pending':1,'deep_analysis_complete':False}
        backend.list_records.return_value=[];backend.detail.return_value=[]
        backend.list_batches.return_value=[]
        self.client=TestClient(app)

    def test_status_excludes_manifest_and_private_scope(self):
        data=self.client.get('/api/preanalysis').json()
        self.assertFalse(data['deep_analysis_complete'])
        self.assertEqual(data['batch']['scope'],{'start_date':'2024-11-03'})
        self.assertNotIn('manifest',data['batch'])

    def test_interval_and_explicit_label_survive_public_status(self):
        scope={'label':'IF 8–10 初读','jif_min':8,'jif_max':10,'jif_max_exclusive':True,'include_conferences':False,'no_paid_models':True}
        backend.status.return_value['batch']['scope']={**scope,'private_path':'D:/private'}
        data=self.client.get('/api/preanalysis?batch_id=explicit-8').json()
        self.assertEqual(data['batch']['scope'],scope)
        backend.status.assert_called_once_with('explicit-8')

    def test_batch_directory_keeps_drafts_auditable_outside_normal_choices(self):
        backend.list_batches.return_value=[
            {'id':'new-8','scope':{'label':'IF 8–10 初读','jif_min':8,'jif_max':10,'jif_max_exclusive':True,'private_path':'D:/private'},'records':2},
            {'id':module._ACCEPTED_LEGACY_BATCH,'scope':{},'records':35120},
            {'id':'unreviewed-draft','scope':{},'records':35000,'manifest':{'raw_path':'D:/private'}},
        ]
        data=self.client.get('/api/preanalysis/batches?limit=3').json()
        self.assertEqual([row['selectable'] for row in data['items']],[True,True,False])
        self.assertEqual([row['directory_status'] for row in data['items']],['labelled_cohort','accepted_legacy','legacy_unreviewed'])
        self.assertIn('IF≥10',data['items'][1]['label'])
        self.assertNotIn('private',json.dumps(data));self.assertNotIn('manifest',json.dumps(data))
        backend.list_batches.assert_called_once_with(limit=4,offset=0)

    def test_batch_directory_paginates_and_is_read_only(self):
        backend.list_batches.return_value=[{'id':str(i),'scope':{}} for i in range(3)]
        data=self.client.get('/api/preanalysis/batches?limit=2&offset=5').json()
        self.assertEqual(len(data['items']),2);self.assertTrue(data['has_more'])
        backend.list_batches.assert_called_once_with(limit=3,offset=5)
        for query in ['limit=101','offset=-1']:
            self.assertEqual(self.client.get('/api/preanalysis/batches?'+query).status_code,422)
        self.assertEqual(self.client.post('/api/preanalysis/batches').status_code,405)

    def test_latest_batch_pagination_and_filters(self):
        backend.list_records.return_value=[{'id':str(i),'title':'paper','candidate_id':'c'+str(i),'eligibility':{'lane':'confirmed_journal','local_evidence_file':'D:/private/evidence.json'}} for i in range(3)]
        data=self.client.get('/api/preanalysis/records?limit=2&offset=4&q=Transformer&lane=confirmed_journal&qualification=confirmed').json()
        self.assertTrue(data['has_more']);self.assertEqual(len(data['items']),2)
        self.assertEqual(data['batch_id'],'batch-1')
        self.assertEqual(backend.list_records.call_args.kwargs,{'batch_id':'batch-1','limit':3,'offset':4,'q':'Transformer','lane':'confirmed_journal','qualification':'confirmed'})
        self.assertNotIn('local_evidence_file',data['items'][0]['eligibility'])

    def test_empty_batch_never_reads_all_batches(self):
        backend.status.return_value={'available':False,'records':0}
        self.assertEqual(self.client.get('/api/preanalysis/records').json()['items'],[])
        backend.list_records.assert_not_called()

    def test_detail_privacy_and_scientific_locators(self):
        backend.detail.return_value=[{'id':'record-1','source_snapshot':{'title':'Paper','source_url':'https://example.org/paper','sections':[{'text':'PRIVATE FULL SOURCE'}],'raw_path':'D:/private/raw.pdf','source_locator':{'heading_path':['Methods','Ablation'],'xml_path':'/article/body/sec[2]','raw_path':'D:/private/raw.xml'}},'analysis':{'deep_analysis_complete':False,'fields':{'method':{'findings':[{'statement':'Source sentence.','evidence':{'quote':'Source sentence.','locator':{'heading_path':['Methods'],'xml_path':'/article/body/sec[2]','path':'src/model.py','raw_path':'D:/private/raw.xml','local_evidence_file':'D:/private/x.json'}}}]}},'code_links':[{'url':'https://github.com/org/repo','path':'src/model.py','verification_status':'verified'}],'source_snapshot':{'sections':['SECRET']},'api_key':'SECRET-KEY','other_file':'D:/private/secret.env'}}]
        data=self.client.get('/api/preanalysis/candidates/candidate-1').json()['items'][0]
        text=json.dumps(data)
        for forbidden in ['PRIVATE FULL SOURCE','raw_path','local_evidence_file','source_snapshot','SECRET-KEY','D:/private']:
            self.assertNotIn(forbidden,text)
        locator=data['analysis']['fields']['method']['findings'][0]['evidence']['locator']
        self.assertEqual(locator['heading_path'],['Methods']);self.assertEqual(locator['xml_path'],'/article/body/sec[2]')
        self.assertEqual(locator['path'],'src/model.py')
        self.assertEqual(data['analysis']['code_links'][0]['path'],'src/model.py')
        backend.detail.assert_called_once_with('candidate-1',batch_id='batch-1')

    def test_mathematical_source_sentences_survive_drive_shaped_prefix(self):
        sentence=r'f:\mathbb{R}^{d} \to \mathbb{R} maps input features to scores.'
        result=module.public_value({'statement':sentence,'quote':sentence,'locator':{'heading_path':['Methods'],'xml_path':'/article/body/sec[1]','path':'src/function.py'}})
        self.assertEqual(result['statement'],sentence);self.assertEqual(result['quote'],sentence)
        self.assertEqual(result['locator']['xml_path'],'/article/body/sec[1]')
        self.assertEqual(module.public_value({'xml_path':'/root/article/body/sec[1]'})['xml_path'],'/root/article/body/sec[1]')
        for path in [r'C:\Users\someone\.env',r'D:\ResearchTechnologyIntelligenceAgent-runtime\private\key.json',r'D:\YanXu\investment-agent\.env']:
            self.assertIsNone(module.public_value(path))

    def test_explicit_batch_is_forwarded_to_current_record_lookup(self):
        backend.status.return_value={'available':True,'batch':{'id':'batch-2'}}
        backend.detail.return_value=[{'id':'active-record','batch_id':'batch-2','source_snapshot':{'title':'Current material'},'analysis':{}}]
        response=self.client.get('/api/preanalysis/candidates/paper-1?batch_id=batch-2')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['batch_id'],'batch-2')
        backend.status.assert_called_once_with('batch-2')
        backend.detail.assert_called_once_with('paper-1',batch_id='batch-2')

    def test_no_batch_cannot_fall_back_to_history(self):
        backend.status.return_value={'available':False,'records':0}
        self.assertEqual(self.client.get('/api/preanalysis/candidates/paper-1').status_code,404)
        backend.detail.assert_not_called()

    def test_missing_records_and_batch_are_404(self):
        self.assertEqual(self.client.get('/api/preanalysis/candidates/missing').status_code,404)
        backend.status.return_value=None
        self.assertEqual(self.client.get('/api/preanalysis?batch_id=missing').status_code,404)

    def test_validation_and_read_only_routes(self):
        for query in ['limit=101','offset=-1','q='+'x'*501,'batch_id=bad%20id']:
            self.assertEqual(self.client.get('/api/preanalysis/records?'+query).status_code,422)
        self.assertEqual(self.client.post('/api/preanalysis/records').status_code,405)
        backend.list_records.assert_not_called()

    def test_urls_and_host_paths_do_not_leak(self):
        projected=module.public_value({'source_url':'file:///D:/private/key','url':'https://secret:password@example.org/x','path':'../../private/key','heading_path':['Abstract'],'xml_path':'/article/front/abstract','private_file':'C:\\Users\\someone\\.env'})
        self.assertIsNone(projected['source_url']);self.assertIsNone(projected['url']);self.assertIsNone(projected['private_file'])
        self.assertNotIn('path',projected);self.assertEqual(projected['xml_path'],'/article/front/abstract')

if __name__=='__main__':unittest.main(verbosity=2)
