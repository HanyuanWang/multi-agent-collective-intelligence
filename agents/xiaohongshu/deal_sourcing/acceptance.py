"""Real saved-data acceptance; no generated company/note enters production."""
import sys,json,time,subprocess,datetime,urllib.request,urllib.error
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from deal_sourcing import service as s

def run():
 report={'at':datetime.datetime.now().isoformat(),'baseline':s.metrics(),'themes':{},'checks':{},'new_platform_searches':0,'new_note_fetches':0,'new_model_calls_by_project_module':0}
 first=s.sync();second=s.sync();report['first_sync']=first;report['idempotent_sync']=second
 assert second['new_projects']==0 and second['new_links']==0
 report['checks']['idempotent_projects_and_links']=True
 selected=None
 for theme in ['RSI','具身智能','AI for Science','AI芯片','AI Coding']:
  start=time.monotonic();r=s.discover(theme,max_results=20);report['themes'][theme]={**r,'elapsed_seconds':round(time.monotonic()-start,3)}
  for p in r['projects']:
   assert p['source_notes'] and all(n['original_url'].startswith('https://www.xiaohongshu.com/') for n in p['source_notes'])
   if p['screening']['category']=='A':assert p['screening']['verified_theme_match']
  if theme=='具身智能':selected=r['projects'][0]
 assert selected
 pid=selected['project_id'];proof=s.get_evidence(pid)
 assert all(e['external_evidence'] for e in proof if e['verdict']=='VERIFIED')
 for e in proof:
  if e['verdict']=='VERIFIED':assert e['review_result_id']
 j1=s.request_verify(pid);j2=s.request_verify(pid);assert j1['job_id']==j2['job_id'];report['checks']['idempotent_verify_job']=True
 report['processed_project_jobs']=s.process_jobs()
 # Actual stdio JSON-RPC subprocess; verifies tools exposed to other agents.
 calls=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2024-11-05'}},
  {'jsonrpc':'2.0','id':2,'method':'tools/list'},
  *[{'jsonrpc':'2.0','id':i,'method':'tools/call','params':{'name':name,'arguments':args}} for i,(name,args) in enumerate([
   ('xhs_discover_projects',{'investment_theme':'RSI','max_results':2}),('xhs_get_project_profile',{'project_id':pid}),
   ('xhs_get_project_evidence',{'project_id':pid}),('xhs_verify_project',{'project_id':pid}),('xhs_get_watchlist',{'investment_theme':'具身智能','max_results':3})],3)]]
 proc=subprocess.run([sys.executable,'-X','utf8','-B',str(s.ROOT/'research_evidence/mcp_stdio.py')],input='\n'.join(json.dumps(x) for x in calls)+'\n',text=True,encoding='utf-8',capture_output=True,timeout=60)
 assert proc.returncode==0,proc.stderr
 responses=[json.loads(x) for x in proc.stdout.splitlines()];assert len(responses)==len(calls)
 assert all('result' in x for x in responses),responses
 report['checks']['mcp_all_five_tools_actual_calls']=True
 report['mcp_tool_names']=[x['name'] for x in responses[1]['result']['tools']]
 base='http://127.0.0.1:18777'
 requests=[('GET','/',None),('POST','/api/investment/xhs/discover',{'investment_theme':'具身智能','max_results':3}),
  ('GET','/api/investment/xhs/projects/'+pid,None),('GET','/api/investment/xhs/projects/'+pid+'/evidence',None),
  ('POST','/api/investment/xhs/projects/'+pid+'/verify',{}),('GET','/api/investment/xhs/metrics',None)]
 report['http']=[]
 for method,path,data in requests:
  req=urllib.request.Request(base+path,data=json.dumps(data).encode() if data is not None else None,method=method,headers={'Content-Type':'application/json'})
  with urllib.request.urlopen(req,timeout=30) as response:
   body=response.read();report['http'].append({'path':path,'status':response.status,'bytes':len(body)})
 report['cumulative']=s.metrics()
 with s.s.db() as c:
  profiles=[s.profile(x['project_id'],list(s.terms_for('具身智能')),c) for x in c.execute('select project_id from venture_projects where merged_into is null').fetchall()]
  report['project_identity_supported']=sum(p['identity_status']=='VERIFIED' for p in profiles)
  report['project_product_or_technology_supported']=sum(bool(p['screening']['basis']['technology'] or p['screening']['basis']['product']) for p in profiles)
  report['projects_with_financing_field_support']=sum(any(e['field_name'] in ('amount_text','round','investors') for e in p['verified_facts']) for p in profiles)
  report['sample']=selected
 out=s.ROOT/'runtime'/('deal-sourcing-acceptance-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'.json')
 out.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
 print(json.dumps({'report':str(out),'checks':report['checks'],'cumulative':report['cumulative'],'identity_supported':report['project_identity_supported'],'product_or_technology_supported':report['project_product_or_technology_supported'],'financing_field_support':report['projects_with_financing_field_support'],'theme_totals':{k:v['total_matching_projects'] for k,v in report['themes'].items()}},ensure_ascii=False))
 return report

if __name__=='__main__':run()
