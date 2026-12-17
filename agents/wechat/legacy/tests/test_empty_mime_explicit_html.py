import unittest
from unittest.mock import patch
import wi_quantitative_transport as qv

class EmptyMimeExplicitHTML(unittest.TestCase):
 def body(self,lead=b'<html>'):
  return lead+b'<head><title>Actual public article</title></head><body><main><p>'+b'Public body with enough complete sentences and original text. '*4+b'</p></main></body></html>'
 def parse(self,body,ct=''):
  return qv._parse_body_uncached(body,ct,'https://public.example.test/article')[0]
 def test_empty_mime_explicit_html(self):
  d=self.parse(self.body())
  self.assertNotIn('<html>',d['text'])
  self.assertEqual(d['response_type_evidence']['received_content_type'],'')
  self.assertFalse(d['response_type_evidence']['http_header_modified'])
 def test_doctype_and_bom(self):
  self.assertIn('Public body',self.parse(self.body(b'\xef\xbb\xbf  <!DOCTYPE html>\n<html lang="zh">'))['text'])
 def test_none_header_is_not_invented_http_type(self):
  d=self.parse(self.body(),None)
  self.assertEqual(d['response_type_evidence']['effective_parser_type'],'text/html')
 def test_declared_binary_is_not_overridden(self):
  with self.assertRaisesRegex(ValueError,'Unsupported'):self.parse(self.body(),'application/octet-stream')
 def test_json_does_not_become_html(self):
  with self.assertRaisesRegex(ValueError,'Unsupported'):self.parse(b'{"text":"<html>not an article</html>"}')
 def test_only_script_does_not_become_html(self):
  with self.assertRaisesRegex(ValueError,'Unsupported'):self.parse(b'<script>window.location="challenge";</script>')
 def test_short_html_fails_body_guard(self):
  with self.assertRaisesRegex(ValueError,'insufficient'):self.parse(b'<html><body>short</body></html>')
 def test_existing_credentials_guard_runs_first(self):
  with self.assertRaisesRegex(ValueError,'Credential-bearing'):self.parse(self.body().replace(b'<main>',b'<main> X-Amz-Credential=private '))
 def test_declared_html_parse_unchanged(self):
  d=self.parse(self.body(),'text/html; charset=utf-8')
  self.assertNotIn('response_type_evidence',d)
 def test_parser_does_not_fetch(self):
  with patch.object(qv.acquisition,'fetch_public',side_effect=AssertionError('No network')),patch.object(qv.channels,'consume_request',side_effect=AssertionError('No budget')):
   self.assertIn('Public body',self.parse(self.body())['text'])
if __name__=='__main__':unittest.main()
