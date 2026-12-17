"""Local research lookups remain authenticated while acquisition stays paused."""
import os,sys,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import server,wi_reference_api as api
from fastapi.testclient import TestClient
from fastapi.responses import JSONResponse
class LocalReferenceReadTests(unittest.TestCase):
 def setUp(self):
  self.client=TestClient(server.app);self.env=patch.dict(os.environ,{'WI_READ_ONLY':'1'});self.env.start()
 def tearDown(self):self.env.stop()
 def test_local_lookup_reaches_authenticated_api_with_read_budget(self):
  seen={}
  def invoke(request,scope,operation,params,fn,status=200):
   seen.update(scope=scope,mode=params['search_mode'],budget=server.db.HTTP_READ_BUDGET.get())
   return JSONResponse({'query':params['query'],'ok':True})
  with patch.object(api,'_invoke',side_effect=invoke):
   r=self.client.post('/api/research/wechat/search',headers={'x-local-request':'1'},json={'query':'RSI 0.5','search_mode':'local'})
  self.assertEqual(r.status_code,200);self.assertEqual(r.json()['query'],'RSI 0.5')
  self.assertEqual(seen,{'scope':'search','mode':'local','budget':True})
 def test_local_lookup_still_requires_bearer_auth(self):
  with patch.object(api.access,'authenticate',side_effect=api.access.ReferenceError('UNAUTHORIZED','missing',401)),patch.object(api.access,'begin_request',return_value='test'),patch.object(api.access,'finish_request'):
   r=self.client.post('/api/research/wechat/search',headers={'x-local-request':'1'},json={'query':'RSI','search_mode':'local'})
  self.assertEqual(r.status_code,401)
 def test_hybrid_refresh_and_implicit_modes_remain_blocked(self):
  with patch.object(api,'_invoke') as invoke:
   for mode in ('hybrid','refresh',None):
    data={'query':'RSI'}
    if mode:data['search_mode']=mode
    r=self.client.post('/api/research/wechat/search',headers={'x-local-request':'1'},json=data)
    self.assertEqual(r.status_code,423)
   invoke.assert_not_called()
 def test_other_mutations_stay_blocked(self):
  for path in ('/api/research/wechat/refresh','/api/delivery/resume','/api/articles'):
   r=self.client.post(path,headers={'x-local-request':'1'},json={'search_mode':'local'})
   self.assertEqual(r.status_code,423)
 def test_invalid_or_oversized_request_cannot_bypass_pause(self):
  for body in ('{','[]','{"search_mode":"local","query":"'+('x'*65000)+'"}'):
   r=self.client.post('/api/research/wechat/search',headers={'x-local-request':'1','content-type':'application/json'},content=body)
   self.assertEqual(r.status_code,423)
 def test_remote_origin_and_missing_local_marker_stay_denied(self):
  for headers in ({},{'x-local-request':'1','origin':'https://example.org'}):
   r=self.client.post('/api/research/wechat/search',headers=headers,json={'query':'RSI','search_mode':'local'})
   self.assertEqual(r.status_code,403)
if __name__=='__main__':unittest.main()

