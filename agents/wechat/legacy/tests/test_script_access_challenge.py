import unittest
from unittest.mock import patch
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT),str(ROOT/'tests')]
import wi_acquisition as acquisition
import wi_quantitative_transport as transport
import wi_db as db
from test_quantitative_transport import QuantitativeTransportPGTests

CHALLENGE=b"<html><head><script>var arg1='SYNTHETIC_ISOLATED';var cookie_name='acw_sc__v2';window.location.reload();</script></head><body></body></html>"
class StaticChallengeGuards(unittest.TestCase):
 def test_specific_empty_interstitial_detected(self):self.assertTrue(acquisition.script_access_challenge(CHALLENGE))
 def test_real_article_discussing_markers_not_challenge(self):
  self.assertFalse(acquisition.script_access_challenge(CHALLENGE.replace(b'<body></body>',b'<body><article><h1>Security research</h1><p>Analysis of an interstitial</p></article></body>')))
 def test_no_marker_cookie_computation_not_attempted(self):
  self.assertFalse(acquisition.script_access_challenge(b'<html><script>var arg1=1;window.location.reload();</script></html>'))
 def test_application_script_is_not_automatically_access_control(self):self.assertFalse(acquisition.script_access_challenge(b'<html><script>window.app.start();</script></html>'))
 def test_large_real_documents_not_misclassified(self):self.assertFalse(acquisition.script_access_challenge(CHALLENGE+b' '*(129*1024)))
 def test_actual_sse_failure_category_is_access_not_parser(self):self.assertEqual(acquisition.failure_category(CHALLENGE.decode(),200,'https://public.example.test/report.pdf'),'ACCESS_RESTRICTED')
 def test_article_parser_cannot_mark_challenge_complete(self):
  d=acquisition.parse_document(CHALLENGE.decode(),'https://public.example.test/report.pdf','official')
  self.assertEqual(d['integrity_status'],'ACCESS_RESTRICTED');self.assertFalse(d['analysis_allowed'])

class CapturedChallengePGGuards(QuantitativeTransportPGTests):
 def test_actual_200_challenge_receipt_and_terminal_pause(self):
  f=self.fixture()
  def actual(url,*,admission_check=None,**kw):
   admission_check(url)
   return {'url':url,'body':CHALLENGE,'text':CHALLENGE.decode(),'content_type':'text/html; charset=utf-8','status_code':200,'headers':{'content-type':'text/html'},'transport_kind':'validated_public_http'}
  with patch.object(transport.acquisition,'fetch_public',new=actual):r=transport.capture_http(f['task'])
  self.assertEqual(r['state'],'BLOCKED')
  receipt=db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(r['receipt_id'],));task=db.one('SELECT * FROM qv_source_tasks WHERE task_id=%s',(f['task']['task_id'],))
  self.assertEqual(receipt['http_status'],200);self.assertEqual(receipt['response_type'],'text/html; charset=utf-8');self.assertTrue(receipt['request_sent']);self.assertEqual(receipt['body_sha256'],transport.sha(CHALLENGE));self.assertIsNone(receipt['envelope_path'])
  self.assertEqual(task['status'],'ACCESS_BLOCKED');self.assertEqual(task['blocked_state'],'AUTH_REQUIRED');self.assertIsNone(task['worker_token']);self.assertIsNone(transport.claim_task(f['run'],task['task_id']))
  with self.assertRaisesRegex(ValueError,'completed actual source text'):transport.source_for_packet(r['receipt_id'],'official_financial')

if __name__=='__main__':unittest.main()
