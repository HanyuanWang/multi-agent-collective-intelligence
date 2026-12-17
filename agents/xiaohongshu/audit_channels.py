import urllib.request,urllib.error,json,datetime,hashlib
from pathlib import Path
root=Path(__file__).resolve().parent
out=root/'runtime'/'channel-audit';out.mkdir(parents=True,exist_ok=True)
urls={
'qovia_terms':'https://www.qovia.ai/zh/terms/',
'qovia_detail':'https://www.qovia.ai/zh/docs/api-reference/raw.xiaohongshu.note/',
'qovia_pricing':'https://www.qovia.ai/zh/pricing/',
'socialdatax_docs':'https://socialdatax.com/api-docs/xhs/',
'socialdatax_pricing':'https://socialdatax.com/',
'xhs_mcp_license':'https://raw.githubusercontent.com/tongxin929/xhs-mcp/main/LICENSE',
'socialdatax_license':'https://raw.githubusercontent.com/devinchen2014/xiaohongshu-xhs-rednote-mcp/main/LICENSE',
'bamboo_detail':'https://marketplace.bamboodatalab.com/zh/api/xiaohongshu/note-detail-v1',
'identity':'https://www.linkincubator.com/faq',
'qovia_no_auth':'https://api.qovia.ai/v1/raw/xiaohongshu/note?note_id=6a14846d000000000702d0d4',
'socialdatax_no_auth':'https://mcp.socialdatax.com/xhs/mcp'}
results=[]
for name,url in urls.items():
 try:
  req=urllib.request.Request(url,headers={'User-Agent':'XHSIntelligenceChannelEvaluation/0.2'})
  with urllib.request.urlopen(req,timeout=12) as r:status=r.status;body=r.read(3000000)
 except urllib.error.HTTPError as e:status=e.code;body=e.read(100000)
 except Exception as e:status='network_error';body=str(e).encode()
 path=out/(name+'.txt');path.write_bytes(body)
 results.append({'name':name,'url':url,'status':status,'sha256':hashlib.sha256(body).hexdigest(),'file':str(path),'time':datetime.datetime.now(datetime.timezone.utc).isoformat()})
 print(name,status,flush=True)
(out/'manifest.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
