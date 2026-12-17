"""Read-only baseline for the two-year reconstruction; preserves every run."""
import collections
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store

START='2024-11-03'
END='2026-11-02'
CORE=['cs.AI','cs.LG','cs.CL','cs.CV','cs.RO','cs.MA','cs.IR','stat.ML']


def main():
    counts={table:store.one('SELECT count(*) AS n FROM '+table)['n'] for table in (
        'research_artifacts','artifact_versions','evidence','research_candidates','candidate_versions',
        'research_jobs','monitor_subscriptions','monitor_runs','source_registry')}
    artifacts=store.rows('''SELECT a.id,a.kind,a.title,a.source_url,
        v.document->>'content_status' AS content_status,v.extraction->>'analysis_status' AS analysis_status,
        v.document->'coverage' AS coverage,v.extraction->'coverage' AS analysis_coverage
        FROM research_artifacts a LEFT JOIN artifact_versions v ON a.current_version=v.id ORDER BY a.created_at''')
    papers=store.rows("""SELECT id,candidate_key,title,canonical_url,
        metadata->>'first_submitted_at' AS first_submitted_at,
        metadata->>'created' AS created,metadata->>'published' AS published,
        metadata->>'version_at' AS version_at,metadata->'categories' AS categories,
        metadata->>'discovery' AS discovery,status
        FROM research_candidates WHERE kind='paper'""")
    month=collections.Counter()
    target_month=collections.Counter()
    category=collections.Counter()
    unknown=[]
    outside=0
    for paper in papers:
        # Only an explicitly named original-submission field is accepted as the
        # historical inclusion date. published can mean RSS announcement date.
        original=paper['first_submitted_at']
        if original and len(original)>=10 and original[:10][4:5]=='-' and original[:10][7:8]=='-':
            date=original[:10]
            month[date[:7]]+=1
            if START<=date<=END:
                target_month[date[:7]]+=1
            else:
                outside+=1
        else:
            unknown.append({'id':paper['id'],'candidate_key':paper['candidate_key'],
                            'discovery':paper['discovery'],'published_hint':paper['published']})
        for label in paper['categories'] or []:
            if isinstance(label,str):
                category[label]+=1
    jobs=store.rows("""SELECT id,mode,status,stage,scope,budget,cursor,checkpoint,retry_count,error,
                     started_at,heartbeat,last_success_at,next_run_at,created_at,updated_at
                     FROM research_jobs ORDER BY created_at""")
    pending=[row for row in jobs if row['status'] in ('queued','running','retry_wait','paused','scheduled','dead_letter','failed')]
    groups=collections.Counter((row['status'],row['scope'].get('provider','unknown'),row['mode']) for row in pending)
    errors=collections.Counter(str((row['error'] or {}).get('code','none')) for row in pending)
    # A checkpoint document can contain a full paper. Report progress identifiers,
    # not duplicate all body text into the diagnostic artifact.
    brief=[]
    for row in pending:
        cp=row.pop('checkpoint') or {}
        row['checkpoint_summary']={key:cp.get(key) for key in ('pages','metadata_seen','processed','retry','candidate_retry','exhausted','partition_required') if key in cp}
        row['checkpoint_summary']['pending_candidates']=len(cp.get('pending',[]))
        row['checkpoint_summary']['document_saved']='document' in cp
        brief.append(row)
    monitors=store.rows('SELECT id,name,provider,config,enabled,last_success_at,last_error,coverage,active_job_id,next_due_at FROM monitor_subscriptions ORDER BY created_at')
    historical= [m for m in monitors if m['config'].get('start_date') or m['config'].get('end_date') or m['provider'].startswith('oai')]
    configured_categories=sorted({label for m in monitors for label in m['config'].get('categories',[]) if isinstance(label,str)})
    result={
        'captured_at':store.timestamp(),'target':{'first_submission_start':START,'first_submission_end_inclusive':END,'core_categories':CORE},
        'counts':counts,'candidate_counts_by_kind':store.rows('SELECT kind,count(*) AS n FROM research_candidates GROUP BY kind'),
        'acquired_artifacts':artifacts,
        'completed_deep_analysis':sum(a['analysis_status'] in ('complete','completed','deep_analysis_complete') for a in artifacts),
        'papers_with_explicit_first_submission':len(papers)-len(unknown),
        'papers_first_submission_in_target':sum(target_month.values()),
        'papers_first_submission_outside_target':outside,'unknown_first_submission_count':len(unknown),
        'unknown_date_examples':unknown[:10],'first_submission_months':dict(sorted(month.items())),
        'target_first_submission_months':dict(sorted(target_month.items())),
        'core_category_local_counts':{label:category[label] for label in CORE},
        'configured_category_monitors':configured_categories,'missing_new_core_category_monitors':sorted(set(CORE)-set(configured_categories)),
        'pending_count':len(pending),'pending_groups':[{'status':k[0],'provider':k[1],'mode':k[2],'count':v} for k,v in sorted(groups.items())],
        'pending_error_codes':dict(errors),'pending_tasks':brief,'monitor_count':len(monitors),
        'monitor_provider_counts':dict(collections.Counter(m['provider'] for m in monitors)),
        'fulltext_policies':[{'id':m['id'],'name':m['name'],'policy':m['config'].get('fulltext_policy')} for m in monitors if m['config'].get('fulltext_policy')],
        'historical_configurations':historical,'oai_monitor_configured':any(m['provider'].startswith('oai') for m in monitors),
        'verified_two_year_coverage':False,'source_denominator':None,
        'denominator_reason':'No completed OAI/source partition ledger existed at baseline; local count is not source population',
        'legacy_limits':[
          {'limit':50,'layer':'arXiv monitor page size','whole_task_cap':False,'note':'4 pages/time budget auto-continue; recent update watermark ends the configured window'},
          {'limit':30000,'layer':'ordinary arXiv search result window','whole_task_cap':'upstream_window','note':'needs_partition pauses; cannot stand in for two-year full index'},
          {'limit':1000,'layer':'GitHub search result window','whole_task_cap':'upstream_window','note':'incomplete_results/partition flags must be handled'},
          {'limit':4,'layer':'configured official publications frontier pages','whole_task_cap':True,'note':'finite institution-page frontier, not complete publication history'},
          {'limit':1,'layer':'AI topic fulltext selection per cycle','whole_task_cap':'per_cycle_priority_budget','note':'metadata retained; other category scans have fulltext disabled'}],
        'runtime':json.loads((ROOT/'data/service/runtime.json').read_text('utf-8')),
        'safety':{'read_only':True,'production_mutations':0,'model_calls':0},
        'oai_semantic_risk':'OAI datestamp is record-update time. Harvest update partitions from target start through frozen harvest cutoff (including updates after target end), then select by explicit v1/created date. A target-end datestamp cutoff alone can omit target-window papers updated later.'
    }
    try:
        import win32com.client
        service=win32com.client.Dispatch('Schedule.Service')
        service.Connect()
        task=service.GetFolder('\\').GetTask('ResearchTechnologyIntelligenceAgent')
        result['scheduled_task']={'name':task.Name,'state':task.State,'last_result':task.LastTaskResult,
            'action':task.Definition.Actions.Item(1).Arguments,'logon_type':task.Definition.Principal.LogonType}
    except Exception as exc:
        result['scheduled_task']={'unavailable':type(exc).__name__}
    dest=ROOT/'data/acceptance'/('historical-baseline-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    with dest.open('x',encoding='utf-8') as output:
        json.dump(result,output,ensure_ascii=False,indent=2,default=str)
    print(json.dumps({'record':str(dest),'counts':counts,'pending_count':len(pending),
        'pending_groups':result['pending_groups'],'deep_analysis_complete':result['completed_deep_analysis'],
        'target_first_submitted':result['papers_first_submission_in_target'],
        'unknown_first_submission':len(unknown),'months':result['target_first_submission_months'],
        'oai_monitor_configured':result['oai_monitor_configured'],'new_core_missing':result['missing_new_core_category_monitors']},ensure_ascii=False),flush=True)


if __name__=='__main__':
    main()
