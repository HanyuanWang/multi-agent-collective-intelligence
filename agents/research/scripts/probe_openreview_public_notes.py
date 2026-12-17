"""One bounded public-resource check using the actual public group's invitation."""
import json,sys
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlencode
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import acquisition,store

if __name__=='__main__':
 url='https://api2.openreview.net/notes?'+urlencode({'invitation':'ICLR.cc/2025/Conference/-/Submission','limit':2,'offset':0})
 try:
  response=acquisition.fetch(url,2_000_000);payload=json.loads(response['body'])
  result={**{key:response.get(key) for key in ('url','raw_sha256','raw_path','fetched_at')},
          'status':'success','count':payload.get('count'),'keys':list(payload),'notes':payload.get('notes',[])}
 except Exception as exc:
  result={'url':url,'status':'failed','code':getattr(exc,'code',type(exc).__name__),'error':str(exc),'retry_after':getattr(exc,'retry_after',None)}
 result.update(checked_at=store.timestamp(),anonymous=True,boundary='Public group says public_submissions=true. A resource-specific probe is not authentication to private notes or complete venue/provider coverage.')
 target=ROOT/'data/acceptance'/('openreview-public-notes-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
 target.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
 print(json.dumps({'record':str(target),**{k:v for k,v in result.items() if k!='notes'}},ensure_ascii=False),flush=True)
