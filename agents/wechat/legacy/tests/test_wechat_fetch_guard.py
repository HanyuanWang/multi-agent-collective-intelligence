import json,os,subprocess,threading,unittest,uuid
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch
import wi_wechat_agent_kit as kit

class FetchGuardTests(unittest.TestCase):
 def setUp(self):
  self.counts={}
  counts=self.counts
  class Handler(BaseHTTPRequestHandler):
   def do_GET(self):
    counts[self.path]=counts.get(self.path,0)+1
    if self.path=='/first':
     self.send_response(302);self.send_header('Location','/second');self.end_headers()
    else:
     self.send_response(200);self.send_header('Content-Type','text/plain');self.end_headers();self.wfile.write(b'loopback fixture only')
   def log_message(self,*args):pass
  self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
  self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
  self.origin='http://127.0.0.1:'+str(self.server.server_port)
 def tearDown(self):
  self.server.shutdown();self.server.server_close();self.thread.join(timeout=3)
 def run_js(self,script,origin=None):
  runtime=kit.runtime_info();self.assertTrue(runtime['installed'])
  event=kit.RUNTIME/'tmp'/('guard-test-'+uuid.uuid4().hex+'.json')
  env={k:v for k,v in os.environ.items() if k.upper() in ('PATH','SYSTEMROOT','WINDIR','COMSPEC','PATHEXT')}
  env.update(YANXU_KIT_ALLOWED_ORIGIN=self.origin if origin is None else origin,YANXU_KIT_GUARD_EVENT_PATH=str(event),TEMP=str(kit.RUNTIME/'tmp'),TMP=str(kit.RUNTIME/'tmp'))
  result=subprocess.run([runtime['node_path'],'--import',kit.FETCH_GUARD.as_uri(),'--input-type=module','-e',script],capture_output=True,text=True,encoding='utf-8',env=env,timeout=15,shell=False)
  self.assertEqual(result.returncode,0,result.stderr)
  return json.loads(result.stdout),json.loads(event.read_text('utf-8')) if event.exists() else None
 def test_redirect_and_second_http_request_are_not_sent(self):
  js='const origin='+json.dumps(self.origin)+"; const errors=[]; for(const path of ['/first','/second']) {try {await fetch(origin+path);}catch(e){errors.push(e.code);}} console.log(JSON.stringify(errors));"
  result,event=self.run_js(js)
  self.assertEqual(result,['CLI_REDIRECT_BLOCKED','CLI_REQUEST_LIMIT'])
  self.assertEqual(self.counts,{'/first':1});self.assertEqual(event['http_status'],302)
  self.assertEqual(event['requests_sent'],1)
 def test_second_successful_origin_request_is_blocked(self):
  js='const origin='+json.dumps(self.origin)+"; const first=await fetch(origin+'/ok'); let code;try{await fetch(origin+'/second');}catch(e){code=e.code;}console.log(JSON.stringify({first:first.status,code}));"
  result,event=self.run_js(js)
  self.assertEqual(result,{'first':200,'code':'CLI_REQUEST_LIMIT'});self.assertEqual(self.counts,{'/ok':1})
 def test_other_origin_never_reaches_server(self):
  js='try{await fetch('+json.dumps(self.origin+'/blocked')+');console.log(JSON.stringify({unexpected:true}));}catch(e){console.log(JSON.stringify({code:e.code}));}'
  result,event=self.run_js(js,origin='https://weixin.sogou.com')
  self.assertEqual(result,{'code':'CLI_ORIGIN_BLOCKED'});self.assertEqual(self.counts,{})
  self.assertEqual(event['requests_sent'],0)
 def test_local_operation_cannot_open_http(self):
  js='try{await fetch('+json.dumps(self.origin+'/blocked')+');console.log(JSON.stringify({unexpected:true}));}catch(e){console.log(JSON.stringify({code:e.code}));}'
  result,event=self.run_js(js,origin='')
  self.assertEqual(result,{'code':'CLI_NETWORK_DISABLED'});self.assertEqual(self.counts,{})

 def test_python_does_not_accept_swallowed_hybrid_redirect(self):
  info=kit.runtime_info()
  fixture=kit.RUNTIME/'tmp'/('hybrid-fixture-'+uuid.uuid4().hex+'.mjs')
  fixture.write_text('try{await fetch('+json.dumps(self.origin+'/first')+');}catch(e){} console.log(JSON.stringify({success:true,data:{articles:[],warnings:["connector error swallowed"]}}));','utf-8')
  with patch.object(kit,'CLI',fixture),patch.object(kit,'runtime_info',return_value=info):
   payload,receipt=kit._execute(['query'],admitted_url=self.origin)
  self.assertFalse(payload['success']);self.assertEqual(payload['code'],'CLI_REDIRECT_BLOCKED')
  self.assertTrue(payload['upstream_response']['success'])
  self.assertEqual(self.counts,{'/first':1});self.assertEqual(receipt['transport_guard']['requests_sent'],1)

if __name__=='__main__':unittest.main()
