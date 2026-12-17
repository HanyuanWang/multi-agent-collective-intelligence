"""Bounded URL-specific byte caps; fixtures remain in isolated PG schema."""
import sys,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_channels as channels
import wi_quantitative_transport as transport
from tests import test_quantitative_transport as transport_tests
class ResponseSizeSelectionTests(unittest.TestCase):
 def test_ordinary_sources_keep_twelve_mib(self):
  for u in ['https://public.example.test/article','https://public.example.test/page.html','https://public.example.test/download?format=pdf']:
   with self.subTest(url=u):self.assertEqual(transport._response_max_bytes(u),12*1024*1024)
 def test_explicit_pdf_path_allows_bounded_thirty_two_mib(self):
  for u in ['https://public.example.test/report.pdf','https://public.example.test/REPORT.PDF','https://public.example.test/card.pdf?pubDate=20260416']:
   with self.subTest(url=u):self.assertEqual(transport._response_max_bytes(u),32*1024*1024)
 def test_non_file_suffix_query_fragment_do_not_raise_limit(self):
  for u in ['https://public.example.test/file.pdf.exe','https://public.example.test/file.pdf/','https://public.example.test/page?download=report.pdf','https://public.example.test/page#report.pdf','https://public.example.test/file%2Epdf']:
   with self.subTest(url=u):self.assertEqual(transport._response_max_bytes(u),12*1024*1024)
 def test_credential_url_cannot_get_larger_limit(self):
  with self.assertRaises(ValueError):transport._response_max_bytes('https://public.example.test/report.pdf?token=SYNTHETIC_NOT_CREDENTIAL')
 def test_native_parser_version_and_caps_remain_explicit(self):
  self.assertEqual(transport.PARSER_VERSION,'quantitative-public-parser-1.0')
  self.assertEqual((transport.DEFAULT_RESPONSE_MAX_BYTES,transport.PDF_RESPONSE_MAX_BYTES),(12*1024*1024,32*1024*1024))
class ResponseSizePGTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):transport_tests.QuantitativeTransportPGTests.setUpClass.__func__(cls)
 @classmethod
 def tearDownClass(cls):transport_tests.QuantitativeTransportPGTests.tearDownClass.__func__(cls)
 fixture=transport_tests.QuantitativeTransportPGTests.fixture
 def pdf_task(self,f):
  e=transport.ensure_source_task(f['run'],f['url']+'/official.pdf',[f['rid']]);return transport.claim_task(f['run'],e['task_id'])
 def checked_fetch(self,f,limit):
  def fetch(url,*,admission_check=None,**kw):
   self.assertEqual(kw['max_bytes'],limit);self.assertTrue(kw['respect_robots']);self.assertEqual(kw['timeout'],24);self.assertIs(admission_check,transport._host_check);admission_check(url)
   return {'url':url,'body':f['body'],'content_type':'text/html','status_code':200,'headers':{},'transport_kind':'validated_public_http'}
  return fetch
 def test_ordinary_capture_passes_twelve_mib_and_existing_guards(self):
  f=self.fixture()
  with patch.object(transport.acquisition,'fetch_public',self.checked_fetch(f,12*1024*1024)):r=transport.capture_http(f['task'])
  self.assertEqual(r['state'],'READ');s=db.one('SELECT admission FROM qv_http_receipts WHERE receipt_id=%s',(r['receipt_id'],));self.assertEqual(s['admission']['response_max_bytes'],12*1024*1024)
 def test_explicit_pdf_capture_passes_thirty_two_mib_and_real_receipt(self):
  f=self.fixture();task=self.pdf_task(f)
  with patch.object(transport.acquisition,'fetch_public',self.checked_fetch(f,32*1024*1024)):r=transport.capture_http(task)
  self.assertEqual(r['state'],'READ');s=db.one('SELECT admission FROM qv_http_receipts WHERE receipt_id=%s',(r['receipt_id'],));self.assertEqual(s['admission']['response_max_bytes'],32*1024*1024);self.assertEqual(s['admission']['response_size_policy'],'explicit-pdf-32mib-v1')
 def test_pdf_auth_hold_never_consumes_or_requests(self):
  f=self.fixture();task=self.pdf_task(f);error=channels.ChannelBlocked('verification_reads','AUTH_REQUIRED','Synthetic held PDF',host='synthetic.example.test',admission_blocked=True)
  with patch.object(transport,'_host_check',side_effect=error),patch.object(transport.channels,'consume_request',side_effect=AssertionError('must not consume')),patch.object(transport.acquisition,'fetch_public',side_effect=AssertionError('must not request')):r=transport.capture_http(task)
  self.assertEqual(r['state'],'BLOCKED');self.assertFalse(r['request_sent']);s=db.one('SELECT http_status,admission FROM qv_http_receipts WHERE receipt_id=%s',(r['receipt_id'],));self.assertIsNone(s['http_status']);self.assertFalse(s['admission']['admitted'])
 def test_pdf_redirect_target_keeps_existing_admission_callback(self):
  f=self.fixture();task=self.pdf_task(f);visited=[]
  def hold(url):
   visited.append(url)
   if 'held.example.test' in url:raise channels.ChannelBlocked('verification_reads','AUTH_REQUIRED','Synthetic held redirect',host='held.example.test',admission_blocked=True)
  def fetch(url,*,admission_check=None,**kw):
   self.assertEqual(kw['max_bytes'],32*1024*1024);admission_check('https://held.example.test/target.pdf');raise AssertionError('held redirect must stop')
  with patch.object(transport.net,'inherited_hold',side_effect=hold),patch.object(transport.acquisition,'fetch_public',fetch):r=transport.capture_http(task)
  self.assertEqual(r['state'],'BLOCKED');self.assertIn('https://held.example.test/target.pdf',visited);self.assertNotEqual(db.one('SELECT status FROM qv_source_tasks WHERE task_id=%s',(task['task_id'],))['status'],'READ_PENDING_REVIEW')
if __name__=='__main__':unittest.main()
