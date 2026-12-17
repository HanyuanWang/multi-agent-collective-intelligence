"""Operator entry point. Bounded cached acquisition; no paid LLM or automatic next author."""
import argparse,json,sys,os,hashlib
from pathlib import Path
from urllib.parse import quote
ROOT=Path(__file__).resolve().parents[1]
if not (ROOT/'rt_agent').exists():ROOT=Path('D:/YanXu/investment-agent/research-technology')
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT/'.vendor'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store,researcher_dd
p=argparse.ArgumentParser();p.add_argument('action',choices=['start','status','collect','publish']);p.add_argument('id');p.add_argument('--file');p.add_argument('--limit',type=int,default=3);a=p.parse_args()
if not 1<=a.limit<=5:p.error('limit must be 1..5')
if a.action=='start':print(json.dumps(researcher_dd.start(a.id),default=str));sys.exit()
with store.connection() as c:
 run=c.execute('SELECT * FROM researcher_dd_runs WHERE run_id=%s',(a.id,)).fetchone()
 if not run:raise ValueError('Unknown run')
 if a.action=='status':
  events=c.execute('SELECT stage,details,created_at FROM researcher_dd_events WHERE run_id=%s ORDER BY event_id',(a.id,)).fetchall()
  print(json.dumps({'run':{k:v for k,v in run.items() if k!='checkpoint'},'events':events},default=str,ensure_ascii=False));sys.exit()
if a.action=='publish':print(json.dumps(researcher_dd.publish(a.id,json.loads(Path(a.file).read_text('utf-8')))));sys.exit()
if run['status']!='active':raise ValueError('Completed run cannot collect; start an explicit new round')
profile=run['checkpoint']['profile_at_start']['profile'];name=profile['name']
urls=[profile.get('personal_website'),'https://api.openalex.org/authors?search='+quote(name)+'&per-page=5']
with store.connection() as c:
 ids=c.execute("SELECT provider,external_id,status FROM author_identity_claims WHERE author_id=%s AND provider IN ('openalex','orcid')",(run['author_id'],)).fetchall()
for x in ids:
 if x['provider']=='orcid':urls.append('https://pub.orcid.org/v3.0/'+x['external_id'].rstrip('/').rsplit('/',1)[-1]+'/person')
 elif x['status']=='confirmed':urls.append('https://api.openalex.org/works?filter=author.id:'+x['external_id'].rstrip('/').rsplit('/',1)[-1]+'&per-page=200')
directory=ROOT/'data'/'researcher-dd'/str(run['run_id']);directory.mkdir(parents=True,exist_ok=True)
plan={'author_id':str(run['author_id']),'urls':list(dict.fromkeys(u for u in urls if u)), 'manual_search_tasks':[name+' official education biography',name+' company founder official announcement',name+' laboratory publications code'], 'review_required':['identifier disambiguation','employment dates','3 representative papers','company roles','evidence scoring'],'no_auto_publish':True}
(directory/'plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf-8')
from rt_agent.acquisition import fetch
os.environ['RT_HTTP_TOTAL_TIMEOUT_SECONDS']='20'
log=[];attempted=0
for url in plan['urls']:
 key=hashlib.sha256(url.encode()).hexdigest();dest=directory/(key+'.json');old=json.loads(dest.read_text('utf-8')) if dest.exists() else {}
 if old.get('status')=='retrieved' or old.get('attempts',0)>=3:continue
 if attempted>=a.limit:break
 attempted+=1;item={'url':url,'attempts':old.get('attempts',0)+1}
 try:
  response=fetch(url,max_bytes=8_000_000)
  # Acquisition stores raw body and integrity metadata in existing source archives.
  item.update(status='retrieved',response={k:v for k,v in response.items() if k not in ('body','text','content')})
 except Exception as e:item.update(status='failed',error=type(e).__name__+': '+str(e)[:300])
 dest.write_text(json.dumps(item,default=str,ensure_ascii=False,indent=2),encoding='utf-8');log.append(item)
researcher_dd.checkpoint(a.id,'identity',{'acquisition_log':log,'cache_directory':str(directory),'review_required':True,'model_api_calls':0})
print(json.dumps({'attempted':attempted,'cache_directory':str(directory),'status':'awaiting_evidence_review','automatic_next_author':False},ensure_ascii=False))
