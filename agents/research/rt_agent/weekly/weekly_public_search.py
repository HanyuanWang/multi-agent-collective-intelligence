"""Bounded, cached public-web search without an LLM or paid search API."""
import hashlib,json,time,re
from pathlib import Path
from datetime import datetime,timezone
from urllib.parse import urlsplit

class PublicSearch:
 def __init__(self,cache_dir,backend_order=('duckduckgo','brave'),timeout=10):
  self.root=Path(cache_dir);self.root.mkdir(parents=True,exist_ok=True)
  self.backends=tuple(backend_order);self.timeout=timeout
  if len(self.backends)>2 or any(x not in {'duckduckgo','brave'} for x in self.backends):raise ValueError('Unsupported bounded backend list')
 def search(self,query,max_results=5):
  if not query.strip() or len(query)>500 or not 1<=max_results<=8:raise ValueError('Invalid search bounds')
  key=hashlib.sha256(json.dumps([query,max_results,self.backends],ensure_ascii=False).encode()).hexdigest()
  path=self.root/(key+'.json')
  if path.exists():
   old=json.loads(path.read_text('utf-8'));ttl=604800 if old['status']=='succeeded' else 3600
   if time.time()-old['collected_epoch']<ttl:return {**old,'cache_hit':True}
  from ddgs import DDGS
  DDGS.threads=1
  attempts=[];items=[]
  for backend in self.backends:
   started=time.monotonic()
   try:
    result=DDGS(timeout=self.timeout,verify=True).text(query,backend=backend,max_results=max_results,page=1)
    for row in result:
     url=row.get('href') or row.get('url') or '';p=urlsplit(url)
     if p.scheme not in {'https','http'} or not p.hostname or p.username:continue
     items.append({'title':str(row.get('title') or '')[:300],'url':url,'snippet':str(row.get('body') or '')[:1200]})
    attempts.append({'backend':backend,'status':'succeeded' if items else 'inconclusive_empty','elapsed_seconds':round(time.monotonic()-started,2)})
   except Exception as exc:
    attempts.append({'backend':backend,'status':'failed','error_type':type(exc).__name__,'error_detail':re.sub(r'(https?://)[^/@\s]+:[^/@\s]+@',r'\1[redacted]@',str(exc))[:600],'elapsed_seconds':round(time.monotonic()-started,2)})
   if items:break
  record={'query':query,'provider':'ddgs-9.16.1','status':'succeeded' if items else 'source_unavailable_or_inconclusive',
   'results':items,'attempts':attempts,'collected_at':datetime.now(timezone.utc).isoformat(),'collected_epoch':time.time(),
   'cache_hit':False,'llm_calls':0,'api_fee':None,'fee_note':'No paid search API configured; no billing response available',
   'empty_result_note':'An empty or failed source is not evidence of no startup'}
  temp=path.with_suffix('.tmp');temp.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(path)
  return record
