"""Read-only native host and evidence checks against actual production records."""
import hashlib,json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store
import psutil,win32com.client

runtime=json.loads((ROOT/'data/service/runtime.json').read_text('utf-8'))
children=[]
for name,child in runtime['children'].items():
 proc=psutil.Process(child['pid'])
 expected=str(ROOT/('run.py' if name=='api' else 'stage_worker.py'))
 children.append({'name':name,'pid':proc.pid,'parent_pid':proc.ppid(),
                  'owned':proc.ppid()==runtime['host_pid'] and expected in proc.cmdline(),
                  'created_at':datetime.fromtimestamp(proc.create_time(),timezone.utc).isoformat()})
scheduler=win32com.client.Dispatch('Schedule.Service');scheduler.Connect()
task=scheduler.GetFolder('\\').GetTask('ResearchTechnologyIntelligenceAgent')
native={'state':task.State,'last_task_result':task.LastTaskResult,'enabled':task.Enabled,
        'action_is_own_service':str(ROOT/'service.py') in task.Definition.Actions.Item(1).Arguments,
        'last_task_result_hex':hex(task.LastTaskResult & 0xffffffff),'running_instances':task.GetInstances(0).Count,
        'boundary':'Scheduler state and last trigger result are separate; a running process is not a zero exit result. Nonzero trigger results remain diagnostic gaps.'}
documents=store.rows("""SELECT a.id,a.title,a.source_url,v.id AS version_id,v.document,v.extraction
 FROM research_artifacts a JOIN artifact_versions v ON v.id=a.current_version
 WHERE a.kind='paper' AND v.document->>'content_status'='fulltext_acquired' ORDER BY a.updated_at DESC""")
checks=[]
for row in documents:
 doc=row['document'];ex=row['extraction'];sections=doc.get('sections',[])
 raw=Path(doc['raw_path']) if doc.get('raw_path') else None
 actual_hash=hashlib.sha256(raw.read_bytes()).hexdigest() if raw and raw.is_file() else None
 findings=ex.get('findings',[]);results=ex.get('experiments',[])
 checks.append({'artifact_id':row['id'],'version_id':row['version_id'],'title':row['title'],'source_url':row['source_url'],
   'raw_asset_exists':bool(raw and raw.is_file()),'raw_hash_matches':actual_hash==doc.get('raw_sha256'),
   'section_count':len(sections),'section_headings':[s.get('heading') for s in sections],
   'findings':len(findings),'all_finding_quotes_present':all(any(f.get('quote','') in s.get('text','') for s in sections) and bool(f.get('quote')) for f in findings),
   'result_candidates':len(results),'all_result_quotes_present':all(any(e.get('quote','') in s.get('text','') for s in sections) and bool(e.get('quote')) for e in results),
   'no_independent_reproduction_claim':all(e.get('result_origin')!='platform_reproduced' for e in results),
   'analysis_status':ex.get('analysis_status'),'deep_analysis_complete':False,
   'boundary':'Exact quote/raw integrity checks only; numeric interpretation, datasets, baselines, tables/figures and independent reproduction remain unverified'})
baseline=json.loads((ROOT/'data/acceptance/historical-runtime-20261103T091646145071Z.json').read_text('utf-8'))
current=store.one("SELECT count(*) n FROM research_candidates WHERE kind='paper'")['n']
events=store.rows("SELECT stage,state,count(*) n FROM pipeline_events WHERE created_at>%s::timestamptz GROUP BY stage,state",(baseline['database_summary']['data_as_of'],))
result={'checked_at':store.timestamp(),'native_scheduler':native,'children':children,'fulltext_evidence_checks':checks,
 'continuation':{'baseline_as_of':baseline['database_summary']['data_as_of'],
   'baseline_papers':baseline['database_summary']['all_indexed_papers'],'current_candidate_papers':current,
   'events_since':events,'boundary':'Actual within-session continuation and native restarts; not proof of multi-day reliability'},
 'all_children_owned':all(c['owned'] for c in children),'all_raw_assets_match':all(c['raw_hash_matches'] for c in checks)}
target=ROOT/'data/acceptance'/('history-live-verification-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
target.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
print(json.dumps({'record':str(target),'scheduler':native,'owned_children':sum(c['owned'] for c in children),
 'fulltext_papers_checked':len(checks),'raw_hashes_match':result['all_raw_assets_match'],
 'quote_checks_pass':all(c['all_finding_quotes_present'] and c['all_result_quotes_present'] for c in checks),
 'actual_continuation':result['continuation']},ensure_ascii=False,default=str),flush=True)
