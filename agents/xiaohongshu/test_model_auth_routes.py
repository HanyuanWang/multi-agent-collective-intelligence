import pg_store
import time,unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock,patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
import model_auth_routes as auth

class ModelAuthRouteTests(unittest.TestCase):
 def setUp(self):
  self.logs=[]
  @contextmanager
  def db():yield SimpleNamespace(execute=lambda q,args:self.logs.append(args))
  self.account=Mock();self.account.pending=None
  self.account.status.return_value={'connected':False,'ready':False,'model':'','message':'','persisted':False}
  self.account.begin.return_value='https://auth.openai.com/api/accounts/authorize?state=fixture-only'
  self.patcher=patch.object(auth,'session',return_value=self.account);self.patcher.start();self.addCleanup(self.patcher.stop)
  app=FastAPI();auth.install_model_auth(app,SimpleNamespace(db=db));self.client=TestClient(app)
 def test_status_never_returns_pending_secrets(self):
  self.account.pending={'state':'SECRET_STATE','verifier':'SECRET_VERIFIER','expires':time.time()+60}
  result=self.client.get('/api/model/status')
  self.assertTrue(result.json()['pending_authorization']);self.assertNotIn('SECRET',result.text)
 def test_expired_attempt_is_not_pending(self):
  self.account.pending={'expires':time.time()-1}
  result=self.client.get('/api/model/status').json()
  self.assertFalse(result['pending_authorization']);self.assertEqual(result['authorization_seconds_remaining'],0)
 def test_expired_callback_visible_without_code_logging(self):
  self.account.finish.side_effect=ValueError('登录请求已过期')
  result=self.client.get('/auth/callback?state=SECRET_STATE&code=SECRET_CODE')
  self.assertEqual(result.status_code,400);self.assertIn('已过期',result.text)
  self.account.load_models.assert_not_called();self.assertNotIn('SECRET',str(self.logs))
 def test_success_requires_real_ready_state(self):
  self.account.status.return_value={'ready':True}
  result=self.client.get('/auth/callback?state=fixture&code=fixture')
  self.assertIn('模型已就绪',result.text);self.assertEqual(self.logs[-1][0],'model_auth_callback_completed')
 def test_model_directory_failure_retains_authorized_account(self):
  self.account.load_models.side_effect=ValueError('network fixture')
  result=self.client.get('/auth/callback?state=fixture&code=fixture')
  self.assertIn('账号已授权',result.text);self.assertEqual(self.logs[-1][0],'model_auth_models_pending')
 def test_connect_page_does_not_create_expiring_attempt_until_click(self):
  self.assertEqual(self.client.get('/model/connect').status_code,200);self.account.begin.assert_not_called()
  self.client.post('/api/model/authorize');self.account.begin.assert_called_once_with(18777)
