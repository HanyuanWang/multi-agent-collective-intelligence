"""Local stdio MCP: newline JSON-RPC, no logs on stdout."""
import sys,json
import service as s
TOOLS={
 'xhs_research_search':('Search saved text and OCR evidence',{'query':{'type':'string'},'limit':{'type':'integer','minimum':1,'maximum':20}},['query'],lambda a:s.search(a['query'],a.get('limit',15))),
 'xhs_research_get_note':('Read a specific saved note',{'note_id':{'type':'string'}},['note_id'],lambda a:s.note(a['note_id'])),
 'xhs_research_get_evidence':('Read one located evidence block; OCR is not factual verification',{'evidence_id':{'type':'string'}},['evidence_id'],lambda a:s.evidence(a['evidence_id'])),
 'xhs_research_get_image_evidence':('Read the OCR blocks of a specific image',{'image_id':{'type':'string'}},['image_id'],lambda a:s.image_evidence(a['image_id'])),
 'xhs_research_refresh':('Register already saved image references; does not perform new search or claim extraction completion',{},[],lambda a:s.register())}
from deal_sourcing.mcp_tools import TOOLS as PROJECT_TOOLS
TOOLS.update(PROJECT_TOOLS)
import daily_leads as daily
TOOLS['xhs_startup_leads_search']=('Search low-cost startup candidates; source labels are not independent verification',{'query':{'type':'string'},'limit':{'type':'integer','minimum':1,'maximum':20}},['query'],lambda a:daily.search(a['query'],a.get('limit',15)))

def dispatch(req):
 method=req.get('method');p=req.get('params') or {}
 if method=='initialize':return {'protocolVersion':'2024-11-05','capabilities':{'tools':{}},'serverInfo':{'name':'xhs-research-evidence','version':'0.1.0'}}
 if method=='ping':return {}
 if method=='tools/list':return {'tools':[{'name':name,'description':t[0],'inputSchema':{'type':'object','properties':t[1],'required':t[2],'additionalProperties':False}} for name,t in TOOLS.items()]}
 if method=='tools/call':
  name=p['name'];args=p.get('arguments') or {};t=TOOLS[name]
  if set(args)-set(t[1]) or any(k not in args for k in t[2]):raise ValueError('Invalid arguments')
  return {'content':[{'type':'text','text':json.dumps(t[3](args),ensure_ascii=False,default=str)}],'isError':False}
 raise ValueError('Method not supported')
if __name__=='__main__':
 for line in sys.stdin:
  req={}
  try:
   req=json.loads(line)
   if 'id' not in req:continue
   result={'jsonrpc':'2.0','id':req['id'],'result':dispatch(req)}
  except Exception as e:result={'jsonrpc':'2.0','id':req.get('id'),'error':{'code':-32602,'message':str(e)[:300]}}
  print(json.dumps(result,ensure_ascii=False,default=str),flush=True)
