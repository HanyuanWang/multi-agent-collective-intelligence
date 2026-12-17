import unittest,json
from unittest.mock import patch
from types import SimpleNamespace
from wi_alphapai_transport import call_sync

def response(code=200,data=None,content_type='application/json',extra=''):
    return SimpleNamespace(returncode=0,stdout='HTTP/1.1 '+str(code)+' OK\nContent-Type: '+content_type+'\n'+extra+'\n'+(json.dumps(data) if isinstance(data,dict) else data or ''),stderr='')
class TransportTests(unittest.TestCase):
    def test_session_sse_and_secret_stdin_only(self):
        init=response(data={'id':1,'result':{'protocolVersion':'2025-03-26'}},extra='Mcp-Session-Id: test-session\n')
        event='data: '+json.dumps({'id':2,'result':{'content':[{'type':'text','text':'ok'}]}})+'\n\n'
        with patch('subprocess.run',side_effect=[init,response(202),response(data=event,content_type='text/event-stream')]) as run:
            result=call_sync('https://alphapai-idv.rabyte.cn/alpha/open-api/v1/personal/mcp','TEST_ONLY_TOKEN','hello',{})
            self.assertEqual(result.content[0].text,'ok')
            self.assertEqual(run.call_count,3)
            for args,kw in run.call_args_list:
                self.assertNotIn('TEST_ONLY_TOKEN',str(args));self.assertIn('Authorization: Bearer TEST_ONLY_TOKEN',kw['input'])
                self.assertNotIn('insecure',kw['input']);self.assertNotIn('location',kw['input']);self.assertIn('--disable',args[0])
            self.assertIn('Mcp-Session-Id: test-session',run.call_args.kwargs['input'])
    def test_rate_limit_not_replayed(self):
        with patch('subprocess.run',return_value=response(429,extra='Retry-After: 60\n')) as run:
            with self.assertRaisesRegex(RuntimeError,'HTTP 429; retry_after=60'):call_sync('https://example.test','TEST','hello',{})
            self.assertEqual(run.call_count,1)
    def test_response_id_mismatch_rejected(self):
        with patch('subprocess.run',return_value=response(data={'id':99,'result':{}})) as run:
            with self.assertRaisesRegex(RuntimeError,'ID mismatch'):call_sync('https://example.test','TEST','hello',{})
            self.assertEqual(run.call_count,1)
