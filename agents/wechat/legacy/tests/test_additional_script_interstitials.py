import sys,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT),str(ROOT/'tests')]
import wi_acquisition as a,wi_quantitative_transport as t,wi_db as db
from test_quantitative_transport import QuantitativeTransportPGTests
COOKIE=b'<script>var a="EO_Bot_Ssid";var b="__tst_status";setTimeout("location.href=location.href",1);</script>'
RELOAD=b'<html><head><title></title></head><body><script>location.reload();</script></body></html>'
class AdditionalStaticInterstitials(unittest.TestCase):
 def test_static_cookie_redirect_recognized(self):self.assertTrue(a.script_access_challenge(COOKIE))
 def test_empty_reload_recognized(self):self.assertTrue(a.script_access_challenge(RELOAD))
 def test_window_reload_recognized(self):self.assertTrue(a.script_access_challenge(RELOAD.replace(b'location.reload()',b'window.location.reload()')))
 def test_actual_pdf_signature_not_reinterpreted_as_html(self):self.assertFalse(a.script_access_challenge(b'%PDF-1.7'+COOKIE))
 def test_normal_article_with_refresh_script_retains_parser(self):self.assertFalse(a.script_access_challenge(RELOAD.replace(b'<body>',b'<body><article><h1>AI report</h1><p>Public technical research.</p></article>')))
 def test_visible_substantial_page_not_reinterpreted(self):self.assertFalse(a.script_access_challenge(COOKIE+b'<p>'+b'Ordinary visible discussion. '*10+b'</p>'))
 def test_ordinary_empty_app_script_not_challenge(self):self.assertFalse(a.script_access_challenge(b'<script>app.start();</script>'))
 def test_cookie_marker_without_redirect_not_challenge(self):self.assertFalse(a.script_access_challenge(b'<script>var a="EO_Bot_Ssid",b="__tst_status";</script>'))
 def test_empty_redirect_without_access_pattern_not_challenge(self):self.assertFalse(a.script_access_challenge(b'<script>location.href="/news";</script>'))
 def test_normal_script_quoted_reload_not_challenge(self):self.assertFalse(a.script_access_challenge(b'<script>console.log("location.reload()");</script>'))
class ActualMimeAndPausePG(QuantitativeTransportPGTests):
 def check_captured(self,body,mime):
  f=self.fixture()
  # Each isolated guard scenario owns a separate synthetic host. A prior hold
  # must remain in force; never clear it just to obtain a second response.
  assert db.SCHEMA.startswith('wi_test_')
  url='https://'+f['rid']+'.example.test/article'
  f['task']['url']=url
  db.one('UPDATE qv_source_tasks SET url=%s WHERE task_id=%s RETURNING task_id',(url,f['task']['task_id']))
  def fetch(url,*,admission_check=None,**kw):
   admission_check(url)
   return {'url':url,'body':body,'text':body.decode(),'content_type':mime,'status_code':200,'headers':{'content-type':mime},'transport_kind':'validated_public_http'}
  with patch.object(t.acquisition,'fetch_public',new=fetch):r=t.capture_http(f['task'])
  receipt=db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(r['receipt_id'],));task=db.one('SELECT * FROM qv_source_tasks WHERE task_id=%s',(f['task']['task_id'],))
  self.assertEqual(r['state'],'BLOCKED');self.assertEqual(receipt['http_status'],200);self.assertEqual(receipt['response_type'],mime);self.assertEqual(receipt['body_sha256'],t.sha(body));self.assertTrue(receipt['request_sent']);self.assertIsNone(receipt['envelope_path']);self.assertEqual(task['status'],'ACCESS_BLOCKED');self.assertEqual(task['blocked_state'],'AUTH_REQUIRED');self.assertIsNone(t.claim_task(f['run'],task['task_id']))
 def test_pdf_mime_cookie_script_pauses_before_pdf_parser(self):self.check_captured(COOKIE,'application/pdf')
 def test_empty_html_reload_pauses_with_original_response(self):self.check_captured(RELOAD,'text/html; charset=utf-8')
if __name__=='__main__':unittest.main()
