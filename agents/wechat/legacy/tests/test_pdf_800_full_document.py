"""Actual 654-page retained public report, no new network or production test rows."""
import hashlib,json,unittest
from pathlib import Path
from unittest.mock import patch
from tests import test_quantitative_pdf_proof as base
from tests.test_quantitative_pdf_proof import pdf,db,native,quality
ROOT=Path(__file__).resolve().parents[1]
ACTUAL=ROOT/'runtime/quantitative-verification/quantitative-all-5138-20261106/7acbb6ace7c14cb2a84d22dc3dc80286/response.body'
EXPECTED='9208901029d25a75af069e50773813973101cbee89612c73e3d7ba1a64c33804'

class Actual654ParserTests(unittest.TestCase):
 def test_actual_public_bytes_complete_and_never_authenticate(self):
  body=ACTUAL.read_bytes();self.assertEqual(hashlib.sha256(body).hexdigest(),EXPECTED)
  with patch.object(pdf.pymupdf.Document,'authenticate',side_effect=AssertionError('No password or decryption')),patch.object(native.acquisition,'fetch_public',side_effect=AssertionError('No new HTTP')):
   d=pdf.parse_pdf(body,'https://synthetic.example.test/full-654')
  self.assertEqual(d['page_count'],654);self.assertEqual(len(d['pages']),654);self.assertTrue(d['all_pages_included']);self.assertTrue(d['copy_permission_allowed']);self.assertFalse(d['authentication_or_decryption_called']);self.assertIn('[PDF PAGE 654]',d['text'])
  for p in d['pages']:
   self.assertEqual(hashlib.sha256(p['text'].encode()).hexdigest(),p['text_sha256']);self.assertEqual(d['text'][p['global_text_start']:p['global_text_end']],p['text'])

class Full654ProofPGTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):base.PDFProofPGTests.setUpClass.__func__(cls)
 @classmethod
 def tearDownClass(cls):base.PDFProofPGTests.tearDownClass.__func__(cls)
 def test_actual_last_page_proof_preserves_failed_parent_and_budget(self):
  with patch.object(base,'REAL_PUBLIC_PDF',ACTUAL):f=base.PDFProofPGTests.fixture(self,failed=True,derive=False)
  before=db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(f['native_pdf_id'],));events=db.one('SELECT count(*) n FROM channel_events')['n']
  with patch.object(native.acquisition,'fetch_public',side_effect=AssertionError('No new HTTP')),patch.object(native.channels,'consume_request',side_effect=AssertionError('No new quota')):
   p=pdf.create_pdf_proof(f['native_pdf_id']);s=pdf.source_for_packet(p['proof_id'],'official_financial','Isolated retained report');e=pdf.pdf_evidence(s,654,reason='Actual retained public last page, not a production verification result');v=pdf.validate_pdf_source(s,e)
   self.assertEqual(v['pdf_page'],654);self.assertEqual(v['page_count'],654);self.assertTrue(v['all_pages_included']);quality._source_proof(s,e)
  self.assertEqual(before,db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(f['native_pdf_id'],)));self.assertEqual(events,db.one('SELECT count(*) n FROM channel_events')['n']);self.assertEqual(p['network_requests'],0);self.assertFalse(p['fact_verified'])

if __name__=='__main__':unittest.main()
