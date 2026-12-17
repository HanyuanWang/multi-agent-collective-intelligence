"""Read-only stdio MCP client for one local WeChat business Agent."""
import json,sys,urllib.request,urllib.parse,urllib.error
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/'.local-deps'))
from mcp.server.fastmcp import FastMCP
config=json.loads((ROOT/'agent-config.json').read_text('utf-8'))
AGENT=config['agent_id'];BASE='http://127.0.0.1:'+str(config['port'])+'/api/split'
mcp=FastMCP('yanxu-wechat-'+AGENT)

def get(path,params=None,namespace='split'):
 if namespace not in ('split','investment'):raise ValueError('Unsupported local API namespace')
 base=BASE if namespace=='split' else BASE.rsplit('/',1)[0]+'/investment'
 url=base+path+('?' + urllib.parse.urlencode(params) if params else '')
 try:
  with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url,timeout=30) as r:
   return json.load(r)
 except urllib.error.HTTPError as e:
  return {'error':'HTTP_'+str(e.code),'detail':e.read(2000).decode('utf-8','replace')}
 except OSError:return {'error':'LOCAL_AGENT_UNAVAILABLE','detail':'Start this Agent on its configured localhost port.'}

if AGENT=='research':
 @mcp.tool()
 def wechat_research_search(query:str,limit:int=20,offset:int=0,topic:str='',direction:str='',source:str='',start_date:str='',end_date:str='')->dict:
  """Search this Agent's source-linked research articles locally; no paid discovery."""
  if not 1<=limit<=100 or offset<0:raise ValueError('Invalid pagination')
  return {'agent':'research','articles':get('/articles',{'q':query,'limit':limit,'offset':offset,'topic':topic,'direction':direction,'source':source,'start_date':start_date,'end_date':end_date}),'verification':'See per-record evidence; search is not independent verification.'}
 @mcp.tool()
 def wechat_research_get_article(article_id:str)->dict:
  """Read a research article with saved body and original completeness metadata."""
  return get('/articles/'+urllib.parse.quote(article_id,safe=''))
 @mcp.tool()
 def wechat_research_get_evidence(article_id:str)->dict:
  """Read literal research observations and citation candidates linked to the article."""
  return get('/evidence/'+urllib.parse.quote(article_id,safe=''))
else:
 @mcp.tool()
 def wechat_investment_search(query:str)->dict:
  """Find source-reported financing company candidates; does not assert independent confirmation."""
  return {'agent':'investment','companies':get('/companies',{'q':query})}
 @mcp.tool()
 def wechat_investment_get_company(company_id:str)->dict:
  """Read company candidate, financing timeline and original quotations."""
  return get('/companies/'+urllib.parse.quote(company_id,safe=''))
 @mcp.tool()
 def wechat_investment_get_article(article_id:str)->dict:
  """Read the shared source article referenced by this investment Agent."""
  return get('/articles/'+urllib.parse.quote(article_id,safe=''))
 @mcp.tool()
 def wechat_investment_get_evidence(article_id:str)->dict:
  """Read exact financing quotation offsets and source article IDs."""
  return {'evidence':get('/evidence/'+urllib.parse.quote(article_id,safe=''))}
if AGENT=='investment':
 @mcp.tool()
 def wechat_financing_projects(query:str='',primary_sector:str='',financing_round:str='',investor:str='',disclosed_from:str='',disclosed_to:str='',scope:str='china',limit:int=20,offset:int=0)->dict:
  """Read local financing leads by canonical sector, investor and disclosure date. No paid discovery or Tianyancha requests. Pending company identity, incomplete body and conflict flags must not be promoted to verified facts."""
  if not 1<=limit<=100 or offset<0:raise ValueError('Invalid pagination')
  return get('/projects',{'q':query,'sector':primary_sector,'round_name':financing_round,'investor':investor,'start':disclosed_from,'end':disclosed_to,'scope':scope,'limit':limit,'offset':offset},namespace='investment')
 @mcp.tool()
 def wechat_financing_evidence_detail(company_id:str)->dict:
  """Return financing events, source article quotations and offsets, source grades, missing fields, conflicts and master-registry match status. Registry links may be name-only candidates."""
  return get('/projects/'+urllib.parse.quote(company_id,safe=''),namespace='investment')
 @mcp.tool()
 def wechat_investment_sector_dictionary()->dict:
  """Canonical nine-sector dictionary; each company has at most one primary sector, or remains pending."""
  return {'sectors':get('/sectors',namespace='investment'),'pending_value':None,'selection_rule':'Use company-specific core-product evidence; do not select from keywords alone.'}
 @mcp.tool()
 def wechat_investment_source_status()->dict:
  """Read institution candidates and official-account verification status without enabling collection."""
  return {'sources':get('/sources',namespace='investment')}
 @mcp.tool()
 def wechat_investment_weekly_status()->dict:
  """Read weekly schedule and persisted run outcomes; querying never starts collection."""
  return get('/weekly',namespace='investment')
if __name__=='__main__':mcp.run(transport='stdio')
