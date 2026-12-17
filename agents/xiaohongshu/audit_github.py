import json,urllib.request,urllib.error,hashlib,datetime
from pathlib import Path
ROOT=Path(__file__).resolve().parent/'runtime'/'github-audit';ROOT.mkdir(parents=True,exist_ok=True)
repos=['NanmiCoder/MediaCrawler','Algovate/xhs-mcp','haoyu-haoyu/xhs-mcp','lightaddark/xiaohongshu-mcp','devinchen2014/xiaohongshu-xhs-rednote-mcp']
for repo in repos:
 folder=ROOT/repo.replace('/','--');folder.mkdir(exist_ok=True);manifest=[]
 for label,path in [('metadata',''),('readme','/readme'),('license','/license'),('commits','/commits?per_page=1'),('tree','/git/trees/HEAD?recursive=1')]:
  url='https://api.github.com/repos/'+repo+path
  try:
   with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'VentureIntelligence-OSS-Audit','Accept':'application/vnd.github+json'}),timeout=15) as r:raw=r.read(5000000);status=r.status
  except urllib.error.HTTPError as e:raw=e.read();status=e.code
  except Exception as e:raw=str(e).encode();status='network_error'
  (folder/(label+'.json')).write_bytes(raw);manifest.append({'url':url,'status':status,'sha256':hashlib.sha256(raw).hexdigest(),'at':datetime.datetime.now(datetime.timezone.utc).isoformat()})
  if label in ['readme','license'] and status==200:
   import base64
   d=json.loads(raw);(folder/(label+'.txt')).write_bytes(base64.b64decode(d.get('content','')))
 (folder/'manifest.json').write_text(json.dumps(manifest,indent=2))
 print(repo,[(x['status']) for x in manifest],flush=True)
