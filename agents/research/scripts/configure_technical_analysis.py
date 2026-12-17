"""Seed every currently acquired target-period fulltext, not selected examples."""
import argparse,hashlib,json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store,technical_analysis as analysis

def main(apply=False):
    with store.connection() as conn:
        if not apply:conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='20s'")
        rows=conn.execute('''SELECT a.id artifact_id,a.artifact_key,a.title,v.id source_version_id,
          v.version,v.raw_sha256,v.document->>'raw_path' raw_path,s.target_membership
          FROM research_artifacts a JOIN artifact_versions v ON v.id=a.current_version
          JOIN research_candidates c ON c.candidate_key=a.artifact_key
          JOIN paper_index_state s ON s.candidate_id=c.id
          WHERE a.kind='paper' AND s.target_membership='in_target'
          AND v.document->>'content_status'='fulltext_acquired'
          AND COALESCE(v.extraction->'coverage'->>'deep_analysis_complete','false')<>'true'
          ORDER BY a.id''').fetchall()
        report={'checked_at':store.timestamp(),'dry_run':not apply,'scope':['2024-11-03','2026-11-02'],
          'all_current_fulltexts_selected':True,'items':rows,'queue_ids':[],
          'provider_configured':analysis.config() is not None,'paid_calls_made':0,'old_records_deleted':False}
        stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        if apply:
            path=ROOT/'data/acceptance'/('technical-analysis-cohort-before-'+stamp+'.json')
            with path.open('x',encoding='utf-8') as stream:json.dump(report,stream,ensure_ascii=False,indent=2,default=str)
            report['backup']={'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
            for row in rows:report['queue_ids'].append(analysis.enqueue(conn,row['artifact_id'],row['source_version_id']))
            conn.execute("INSERT INTO budget_windows(role,daily_limit,used) VALUES('technical_analysis',100,0) ON CONFLICT(role) DO NOTHING")
    path=ROOT/'data/acceptance'/('technical-analysis-configuration-'+('applied-' if apply else 'dry-run-')+stamp+'.json')
    with path.open('x',encoding='utf-8') as stream:json.dump(report,stream,ensure_ascii=False,indent=2,default=str)
    print(json.dumps({'proof':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
      'selected_fulltexts':len(rows),'tasks':len(report['queue_ids']),'provider_configured':report['provider_configured'],'dry_run':not apply},ensure_ascii=False))
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');main(parser.parse_args().apply)
