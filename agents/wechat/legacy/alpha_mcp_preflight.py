"""Alpha MCP connection preflight only; never calls article detail or paid tools."""
import asyncio,json,os,sys
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
async def main():
 selection_path=ROOT/'alpha_provider_selection.json'
 if selection_path.exists() and json.loads(selection_path.read_text('utf-8')).get('provider')=='RABYTE_ALPHAPAI':
  print(json.dumps({'state':'PROVIDER_MISMATCH_BLOCKED','message':'This legacy probe targets seek-alpha.cn, not Rabyte AlphaPai. No request sent.','network_requests':0}))
  return
 import httpx
 from mcp import ClientSession
 from mcp.client.streamable_http import streamablehttp_client
 out=ROOT/'acceptance/alpha-whitelist-20261113'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
 out.mkdir(parents=True,exist_ok=False)
 secret=os.environ.get('ALPHA_MCP_CLIENT_SECRET','').strip()
 report={'observed_at':datetime.now(timezone.utc).isoformat(),'endpoint':'https://seek-alpha.cn/mcp/rpc','credentials_present':bool(secret),'paid_tool_calls':0,'article_detail_calls':0,'articles_returned':0,'articles_inserted':0,'actual_fee':None,'fee_status':'NO_BILLING_RECEIPT','whitelist_count':38}
 if not secret:
  try:
   async with httpx.AsyncClient(timeout=20,follow_redirects=False) as client:
    r=await client.post(report['endpoint'],headers={'Accept':'application/json, text/event-stream'},json={'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2024-11-05','capabilities':{},'clientInfo':{'name':'yanxu-alpha-preflight','version':'1'}}})
    report.update(state='AUTH_REQUIRED',http_status=r.status_code,response_type=r.headers.get('content-type'),response_bytes=len(r.content))
  except Exception as exc:report.update(state='AUTH_REQUIRED',connection_error_type=type(exc).__name__)
 else:
  try:
   async with asyncio.timeout(45):
    async with streamablehttp_client(report['endpoint'],headers={'Authorization':'Bearer '+secret}) as (reader,writer,_):
     async with ClientSession(reader,writer) as session:
      initialized=await session.initialize()
      listing=await session.list_tools()
      wanted=[t.model_dump(mode='json') for t in listing.tools if t.name in ('search_wechat_accounts','query_wechat_articles','query_my_credits')]
      (out/'tool-schemas.json').write_text(json.dumps(wanted,ensure_ascii=False,indent=2),'utf-8')
      report.update(state='SCHEMA_DISCOVERED_NOT_DATA_ACCEPTED',available_tools=[t['name'] for t in wanted],server=initialized.serverInfo.model_dump(mode='json'))
  except Exception as exc:report.update(state='CONNECTION_FAILED',error_type=type(exc).__name__)
 (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf-8')
 print(json.dumps({'report':str(out/'report.json'),**report},ensure_ascii=True))
if __name__=='__main__':asyncio.run(main())
