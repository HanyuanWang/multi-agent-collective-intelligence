import unittest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from internal_api import install
class Tests(unittest.TestCase):
 def setUp(self):
  a=FastAPI();install(a);self.c=TestClient(a)
 def test_no_header_rejected(self):self.assertEqual(self.c.get('/internal/pipeline/metrics').status_code,403)
 def test_cross_origin_rejected(self):self.assertEqual(self.c.get('/internal/pipeline/metrics',headers={'x-yanxu-internal':'1','origin':'https://external.example'}).status_code,403)
 def test_unknown_fields_denied(self):self.assertEqual(self.c.post('/internal/discovery/jobs',headers={'x-yanxu-internal':'1'},json={'kind':'keyword','target':'a','imaginary_page':1}).status_code,422)
 def test_real_metrics(self):
  r=self.c.get('/internal/pipeline/metrics',headers={'x-yanxu-internal':'1'});self.assertEqual(r.status_code,200);self.assertGreater(r.json()['counts']['raw_notes'],0)
