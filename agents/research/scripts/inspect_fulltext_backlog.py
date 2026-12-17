"""Read-only fulltext backlog and available complete-text review inputs."""
from datetime import datetime,timezone
from pathlib import Path
import hashlib,json,sys,uuid
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store

def main():
    result={'checked_at':store.timestamp(),'production_mutations':0,'read_errors':[]}
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='20s'")
        queries={
          'budgets':('SELECT * FROM budget_windows',()),
          'fulltext_queue_states':("SELECT state,count(*) n,min(next_run_at) earliest_due,max(heartbeat) latest_heartbeat FROM pipeline_queue WHERE role='fulltext' GROUP BY state",()),
          'fulltext_errors':("SELECT id,kind,state,retry_count,error,next_run_at,cursor->>'artifact_id' artifact_id,payload->>'candidate_id' candidate_id FROM pipeline_queue WHERE role='fulltext' AND error IS NOT NULL ORDER BY next_run_at LIMIT 25",()),
          'fulltexts':('''SELECT a.id,a.artifact_key,a.title,a.source_url,a.current_version,
            v.version,v.raw_sha256,v.document->>'content_status' content_status,
            v.document->>'raw_path' raw_path,v.extraction->>'analysis_status' analysis_status,
            jsonb_array_length(COALESCE(v.document->'sections','[]')) section_count,
            v.document->'coverage' content_coverage,v.extraction->'coverage' analysis_coverage,
            s.target_membership,s.first_submitted_at,s.submission_date_status
            FROM research_artifacts a JOIN artifact_versions v ON v.id=a.current_version
            LEFT JOIN research_candidates c ON c.artifact_id=a.id LEFT JOIN paper_index_state s ON s.candidate_id=c.id
            WHERE a.kind='paper' ORDER BY a.id''',()),
          'roles':('SELECT * FROM service_runtime ORDER BY id',()),
        }
        for name,(sql,args) in queries.items():
            try:
                with conn.transaction():result[name]=conn.execute(sql,args).fetchall()
            except Exception as exc:result['read_errors'].append({'section':name,'error':type(exc).__name__,'message':str(exc)[:300]})
    raw=json.dumps(result,ensure_ascii=False,indent=2,default=str).encode('utf-8')
    path=ROOT/'data/acceptance'/('fulltext-backlog-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
    with path.open('xb') as stream:stream.write(raw)
    print(json.dumps({'path':str(path),'sha256':hashlib.sha256(raw).hexdigest(),'budgets':result.get('budgets'),
      'queue':result.get('fulltext_queue_states'),'fulltexts':result.get('fulltexts'),'errors':result['read_errors']},ensure_ascii=False,default=str))
if __name__=='__main__':main()
