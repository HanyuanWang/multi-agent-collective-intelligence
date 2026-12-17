"""Boundary tests use explicit isolated fixtures; no production database writes."""
import asyncio
import io
import json
import os
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch,MagicMock
from urllib.error import HTTPError,URLError
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from reference_client import ReferenceClient,ReferenceError,validate_base,read_token,NoRedirect,MAX_RESPONSE_BYTES
from reference_mcp import dispatch_tool,definitions

class ClientBoundaryTests(unittest.TestCase):
 def test_base_rejects_credential_redirect_and_insecure_remote(self):
  for value in ['http://example.org','https://example.org','http://127.0.0.1@evil.invalid','http://127.0.0.1/path','http://127.0.0.1?token=x','file:///D:/data']:
   with self.subTest(value=value),self.assertRaises(ReferenceError):validate_base(value)
  self.assertEqual(validate_base('https://research.example.org',True),'https://research.example.org')
  self.assertEqual(validate_base('http://[::1]:18780/'),'http://[::1]:18780')
 def test_missing_or_multiline_token_is_never_sent(self):
  for env in [{},{'WI_REFERENCE_API_KEY':'a\nb'},{'WI_REFERENCE_TOKEN_FILE':'relative.key'}]:
   with self.assertRaises(ReferenceError):read_token(env)
 def test_proxy_disabled_and_redirects_never_forward_credentials(self):
  self.assertIsNone(NoRedirect().redirect_request(None,None,302,'',{},'https://evil.invalid'))
 def test_http_request_has_auth_and_local_header(self):
  client=ReferenceClient(token='isolated-fixture-key');response=MagicMock();response.read.return_value=b'{"results":[]}'
  client._opener=MagicMock();client._opener.open.return_value.__enter__.return_value=response
  client.search('isolated fixture query',search_mode='local',limit=20)
  req=client._opener.open.call_args.args[0]
  self.assertEqual(req.get_header('Authorization'),'Bearer isolated-fixture-key')
  self.assertEqual(req.get_header('X-local-request'),'1')
  self.assertEqual(json.loads(req.data)['search_mode'],'local')
  self.assertNotIn('isolated-fixture-key',repr(client))
 def test_429_is_structured_and_never_retried(self):
  client=ReferenceClient(token='isolated-fixture-key');client._opener=MagicMock()
  body=io.BytesIO(b'{"detail":"Too many requests","request_id":"fixture-request"}')
  client._opener.open.side_effect=HTTPError('http://127.0.0.1',429,'rate',{'Retry-After':'60'},body)
  with self.assertRaises(ReferenceError) as caught:client.search('fixture')
  self.assertEqual(caught.exception.code,'RATE_LIMITED');self.assertEqual(caught.exception.retry_after,'60')
  self.assertEqual(client._opener.open.call_count,1)
 def test_server_error_message_cannot_echo_bearer_secret(self):
  client=ReferenceClient(token='isolated-fixture-key');client._opener=MagicMock()
  client._opener.open.side_effect=HTTPError('http://127.0.0.1',403,'forbidden',{},io.BytesIO(b'{"detail":"reject isolated-fixture-key"}'))
  with self.assertRaises(ReferenceError) as caught:client.get_article('fixture','full')
  self.assertNotIn('isolated-fixture-key',json.dumps(caught.exception.as_dict()))
  self.assertEqual(caught.exception.status,403)
 def test_non_json_and_oversized_response_are_explicit(self):
  client=ReferenceClient(token='isolated-fixture-key')
  for value in [b'<html>blocked</html>',b'[]',b'x'*(MAX_RESPONSE_BYTES+1)]:
   with self.assertRaises(ReferenceError):client._decode(io.BytesIO(value))
 def test_timeout_never_retries_refresh(self):
  client=ReferenceClient(token='isolated-fixture-key');client._opener=MagicMock();client._opener.open.side_effect=URLError('fixture')
  with self.assertRaises(ReferenceError):client.refresh_topic(query='fixture')
  self.assertEqual(client._opener.open.call_count,1)
 def test_identifiers_are_encoded_not_interpolated_as_paths(self):
  self.assertEqual(ReferenceClient._identifier('a/b?c'),'a%2Fb%3Fc')
  with self.assertRaises(ReferenceError):ReferenceClient._identifier('a\nb')
 def test_no_database_or_crawler_imports(self):
  import ast
  for path in [ROOT/'reference_client.py',ROOT/'reference_mcp.py']:
   names=[]
   for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
    if isinstance(node,ast.Import):names.extend(v.name for v in node.names)
    elif isinstance(node,ast.ImportFrom):names.append(node.module or '')
   self.assertFalse(any(n.startswith(('wi_db','psycopg','wi_wechat_agent_kit')) for n in names))

class MCPBoundaryTests(unittest.IsolatedAsyncioTestCase):
 async def test_default_search_is_compact_20_with_structured_content(self):
  client=MagicMock();client.search.return_value={'request_id':'isolated-fixture','results':[]}
  result=await dispatch_tool('wechat_research_search',{'query':'fixture'},lambda:client)
  self.assertFalse(result.isError);self.assertEqual(result.structuredContent['request_id'],'isolated-fixture')
  client.search.assert_called_once_with('fixture',search_mode='hybrid',response_mode='compact',limit=20)
 async def test_full_access_failure_stays_error(self):
  client=MagicMock();client.get_article.side_effect=ReferenceError('FORBIDDEN','Full access is not granted',status=403)
  result=await dispatch_tool('wechat_research_get_article',{'article_id':'fixture','mode':'full'},lambda:client)
  self.assertTrue(result.isError);self.assertEqual(result.structuredContent['error']['http_status'],403)
 async def test_sdk_stdio_initialize_tools_and_missing_auth_error(self):
  from mcp import ClientSession,StdioServerParameters
  from mcp.client.stdio import stdio_client
  env={**os.environ,'WI_REFERENCE_API_KEY':'','WI_REFERENCE_TOKEN_FILE':'','PYTHONDONTWRITEBYTECODE':'1','PYTHONUTF8':'1'}
  params=StdioServerParameters(command=sys.executable,args=['-B',str(ROOT/'reference_mcp.py')],cwd=str(ROOT),env=env)
  async with stdio_client(params) as (incoming,outgoing):
   async with ClientSession(incoming,outgoing) as session:
    init=await session.initialize();listed=await session.list_tools()
    self.assertEqual(init.serverInfo.name,'yanxu-wechat-reference');self.assertEqual(len(listed.tools),6)
    self.assertIn('wechat_research_search',[t.name for t in listed.tools])
    invalid=await session.call_tool('wechat_research_search',{'query':'fixture','limit':9999})
    self.assertTrue(invalid.isError)
    result=await session.call_tool('wechat_research_topics',{})
    self.assertTrue(result.isError);self.assertEqual(result.structuredContent['error']['code'],'AUTH_REQUIRED')

if __name__=='__main__':unittest.main()
