"""Read-only public ACL/OpenReview probes with immutable native raw assets."""
import json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import acquisition,proceedings
from bs4 import BeautifulSoup
from urllib.parse import urljoin,urlsplit,urlencode

if __name__=='__main__':
 results=[]
 urls=[
  'https://aclanthology.org/',
  'https://aclanthology.org/venues/acl/',
  'https://api2.openreview.net/groups?'+urlencode({'id':'ICLR.cc/2025/Conference'}),
  'https://api2.openreview.net/notes?'+urlencode({'content.venueid':'ICLR.cc/2025/Conference','limit':2,'offset':0,'sort':'cdate:asc'}),
 ]
 for url in urls:
  try:
   response=acquisition.fetch(url,64_000_000)
   row={k:response.get(k) for k in ('url','raw_sha256','raw_path','fetched_at')}
   row.update(status='success',bytes=len(response['body']),anonymous=True)
   if urlsplit(url).hostname=='aclanthology.org':
    soup=BeautifulSoup(response['body'],'html.parser')
    links=list(dict.fromkeys(urljoin(response['url'],a['href']) for a in soup.find_all('a',href=True)))
    row['events_2024_2026']=[v for v in links if '/events/' in v and any('-'+str(y)+'/' in v for y in (2024,2025,2026))]
    row['volumes_2024_2026']=[v for v in links if urlsplit(v).hostname=='aclanthology.org' and proceedings.re.fullmatch(r'/(?:volumes/)?20(?:24|25|26)\.[a-z0-9-]+/?',urlsplit(v).path)]
   else:
    payload=json.loads(response['body']);row['keys']=list(payload);row['count']=payload.get('count')
    row['notes']=[{'id':n['id'],'readers':n.get('readers'),'cdate':n.get('cdate'),'pdate':n.get('pdate'),'content':n.get('content')} for n in payload.get('notes',[])]
    row['groups']=[{'id':g['id'],'content':g.get('content')} for g in payload.get('groups',[])]
  except Exception as exc:
   row={'url':url,'status':'failed','code':getattr(exc,'code',type(exc).__name__),'error':str(exc),'retry_after':getattr(exc,'retry_after',None)}
  results.append(row)
 tag=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
 target=ROOT/'data/acceptance'/('public-sources-probe-'+tag+'.json')
 target.write_text(json.dumps({'checked_at':datetime.now(timezone.utc).isoformat(),'results':results,
   'boundary':'Anonymous exact-scope source probes, not full provider coverage; no candidate/index writes'},ensure_ascii=False,indent=2),encoding='utf-8')
 print(json.dumps({'record':str(target),'results':[{k:v for k,v in r.items() if k not in ('notes','groups','events_2024_2026','volumes_2024_2026')}|{'events':len(r.get('events_2024_2026',[])),'volumes':len(r.get('volumes_2024_2026',[]))} for r in results]},ensure_ascii=False),flush=True)
