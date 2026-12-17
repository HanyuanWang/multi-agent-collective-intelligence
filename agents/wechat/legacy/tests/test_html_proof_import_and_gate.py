"""Derived HTML evidence admission in disposable schemas, never production rows."""
import copy,json,unittest,uuid
from pathlib import Path
from unittest.mock import patch
from tests import test_quantitative_html_proof as base
from tests.test_quantitative_html_proof import html,db,native,quality
import wi_corpus_quality as cq

class HtmlImporterAndGateTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):base.HtmlBodyProofPGTests.setUpClass.__func__(cls)
 @classmethod
 def tearDownClass(cls):base.HtmlBodyProofPGTests.tearDownClass.__func__(cls)
 def fixture(self):return base.HtmlBodyProofPGTests.fixture(self)
 def packet(self,f,e=None):
  row=db.one('SELECT source_snapshot FROM qv_items WHERE run_id=%s',(f['run'],))['source_snapshot'];claim=db.one('SELECT observation_id FROM rq_claims WHERE research_id=%s',(row['research_id'],))
  evidence=copy.deepcopy(e or f['e']);evidence['relation']='CONTEXT'
  obj={'schema_version':quality.VERSION,'batch_id':'isolated-html-import-'+uuid.uuid4().hex,'cases':[{'research_id':row['research_id'],'observation_id':claim['observation_id'],'cohort':'commercialization','outcome':'UNVERIFIED','conclusion':'Isolated test of source binding only; this does not establish any fact.','comparison':{'scope_compatible':False,'reason':'No truth assertion in synthetic fixture.'},'external_evidence':[evidence]}]}
  p=self.out/(uuid.uuid4().hex+'.json');p.write_text(json.dumps(obj),'utf-8');return p
 def test_import_persisted_source_and_evidence_gate_with_zero_new_http(self):
  f=self.fixture();before={t:db.one('SELECT count(*) n FROM '+t)['n'] for t in ['articles','article_versions','qv_http_receipts','channel_events']};p=self.packet(f)
  with patch.object(native.acquisition,'fetch_public',side_effect=AssertionError('No HTTP')),patch.object(native.channels,'consume_request',side_effect=AssertionError('No quota')):
   r=quality.import_packet(p);again=quality.import_packet(p)
  self.assertEqual(r['cases'],1);self.assertTrue(again['idempotent_replay']);self.assertEqual(again['case_ids'],r['case_ids']);self.assertEqual(before,{t:db.one('SELECT count(*) n FROM '+t)['n'] for t in before})
  e=db.one('SELECT * FROM rq_external_evidence WHERE case_id=%s',(r['case_ids'][0],));s=db.one('SELECT * FROM rq_sources WHERE id=%s',(e['source_id'],));self.assertEqual(s['method'],'runtime_http_html');self.assertIn('Recovered direct public',e['quote']);self.assertEqual(json.loads(e['location']),f['e']['location'])
  for typ,rid in [('EXTERNAL_SOURCE',s['id']),('EXTERNAL_EVIDENCE',e['id'])]:self.assertEqual(db.one('SELECT quality_status FROM corpus_record_state WHERE record_type=%s AND record_id=%s',(typ,rid))['quality_status'],'ACTIVE')
  self.assertEqual(db.one('SELECT outcome FROM rq_cases WHERE id=%s',(r['case_ids'][0],))['outcome'],'UNVERIFIED')
 def test_import_missing_locator_rejected_before_database_write(self):
  f=self.fixture();e=copy.deepcopy(f['e']);e['location']={};p=self.packet(f,e);before=db.one('SELECT count(*) n FROM rq_imports')['n']
  with self.assertRaisesRegex(ValueError,'location|range'):quality.import_packet(p)
  self.assertEqual(before,db.one('SELECT count(*) n FROM rq_imports')['n'])
 def test_source_document_inventory_does_not_bypass_evidence_locator(self):
  f=self.fixture();p=self.packet(f);r=quality.import_packet(p);e=db.one('SELECT * FROM rq_external_evidence WHERE case_id=%s',(r['case_ids'][0],));s=db.one('SELECT * FROM rq_sources WHERE id=%s',(e['source_id'],))
  with db.connection() as c:
   records=cq.inventory(c);ctx=cq.Context(records,c);self.assertEqual(cq.classify('EXTERNAL_SOURCE',s,s['id'],ctx)['quality_status'],'ACTIVE');bad={**e,'location':'{}'};self.assertEqual(cq.classify('EXTERNAL_EVIDENCE',bad,e['id'],ctx)['reason_code'],'HTML_EVIDENCE_LOCATION_BINDING_FAILED')
  with self.assertRaises(ValueError):quality._source_proof(f['s'],{'quote':f['s']['text'],'relation':'CONTEXT','reason':'Whole source is not an unlocated evidence exception.'})
 def test_import_wrong_original_dom_path_rejected(self):
  f=self.fixture();e=copy.deepcopy(f['e']);e['location']['block_dom_path']='/fabricated';p=self.packet(f,e)
  with self.assertRaisesRegex(ValueError,'location|coordinates'):quality.import_packet(p)

if __name__=='__main__':unittest.main()
