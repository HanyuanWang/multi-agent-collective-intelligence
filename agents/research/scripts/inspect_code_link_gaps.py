"""Read-only bounded code-link evidence inventory for acquired target papers."""
from datetime import datetime,timezone
import hashlib,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store

def main():
    report={'checked_at':store.timestamp(),'production_mutations':0}
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='20s'")
        report['code_links']=conn.execute('SELECT * FROM paper_code_links ORDER BY paper_key,repository_key').fetchall()
        report['assessment_states']=conn.execute('SELECT status,count(*) n FROM paper_code_assessments GROUP BY status').fetchall()
        report['github_jobs']=conn.execute("SELECT status,error->>'code' code,count(*) n,max(last_success_at) latest_success,min(next_run_at) earliest_due FROM research_jobs WHERE scope->>'provider' LIKE 'github%%' GROUP BY status,error->>'code'").fetchall()
        report['github_pipeline']=conn.execute("SELECT kind,state,error->>'code' code,count(*) n,min(next_run_at) earliest_due FROM pipeline_queue WHERE role='github' GROUP BY kind,state,error->>'code'").fetchall()
        report['fulltext_papers']=conn.execute('''SELECT c.id,c.candidate_key,c.title,s.index_date,a.id artifact_id,
          v.id artifact_version_id,v.document FROM research_candidates c JOIN paper_index_state s ON s.candidate_id=c.id
          JOIN research_artifacts a ON a.id=c.artifact_id JOIN artifact_versions v ON v.id=a.current_version
          WHERE c.kind='paper' AND s.index_date BETWEEN '2024-11-03' AND '2026-11-02'
          AND v.document->>'content_status'='fulltext_acquired' ORDER BY c.candidate_key''').fetchall()
        report['repositories']=conn.execute("SELECT id,artifact_key,title,source_url,current_version FROM research_artifacts WHERE kind='repository' ORDER BY updated_at DESC").fetchall()
        report['snapshot_count']=conn.execute("SELECT count(*) n,count(DISTINCT subject_key) subjects FROM monitor_snapshots WHERE subject_key LIKE 'github:%%'").fetchone()
        report['repo_snapshot_names']=conn.execute("SELECT id,subject_key,data->>'full_name' name,data->>'commit_sha' commit_sha,jsonb_object_keys(COALESCE(data->'documents','{}')) path FROM monitor_snapshots WHERE subject_key LIKE 'github:%%' ORDER BY last_seen_at DESC LIMIT 120").fetchall()
    out=ROOT/'data/acceptance'/('code-link-inventory-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    raw=json.dumps(report,ensure_ascii=False,indent=2,default=str).encode()
    with out.open('xb') as f:f.write(raw)
    print(json.dumps({'path':str(out),'sha256':hashlib.sha256(raw).hexdigest(),'links':[(x['paper_key'],x['repository_key'],x['status']) for x in report['code_links']],
      'fulltexts':[{'key':x['candidate_key'],'title':x['title'],'github_links':[l for l in x['document'].get('links',[]) if 'github.com/' in l.get('url','')]} for x in report['fulltext_papers']],
      'github_jobs':report['github_jobs'],'github_pipeline':report['github_pipeline'],'snapshots':report['snapshot_count']},ensure_ascii=False,default=str),flush=True)

if __name__=='__main__':main()
