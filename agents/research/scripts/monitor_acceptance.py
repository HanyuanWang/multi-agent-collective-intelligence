"""Read actual runtime, source coverage, DB records and task logs append-only."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from rt_agent import store


def main():
    report = {'captured_at': store.timestamp(),
              'counts': {table: store.one('SELECT count(*) AS n FROM ' + table)['n'] for table in (
                  'monitor_subscriptions','monitor_runs','research_candidates','candidate_versions',
                  'candidate_observations','monitor_snapshots','monitor_change_events','paper_code_links',
                  'research_artifacts','artifact_versions','evidence','research_entities')},
              'monitor_status': store.rows('''SELECT m.id,m.name,m.provider,m.source_id,m.active_job_id,m.last_success_at,m.last_error,
                               m.coverage,m.next_due_at,j.status AS job_status,j.stage,j.cursor FROM monitor_subscriptions m
                               LEFT JOIN research_jobs j ON j.id=m.active_job_id ORDER BY m.created_at'''),
              'candidate_samples': store.rows('SELECT * FROM research_candidates ORDER BY last_seen_at DESC LIMIT 12'),
              'candidate_counts_by_kind': store.rows('SELECT kind,count(*) AS n FROM research_candidates GROUP BY kind'),
              'paper_samples': store.rows("SELECT * FROM research_candidates WHERE kind='paper' ORDER BY last_seen_at DESC LIMIT 5"),
              'snapshots': store.rows('SELECT id,subject_key,fingerprint,source_url,observed_at,last_seen_at,data->\'coverage\' AS coverage FROM monitor_snapshots ORDER BY last_seen_at DESC LIMIT 10'),
              'event_samples': store.rows('SELECT * FROM monitor_change_events ORDER BY observed_at DESC LIMIT 10'),
              'recent_runs': store.rows('SELECT * FROM monitor_runs ORDER BY created_at DESC LIMIT 15'),
              'latest_logs': store.rows('''SELECT e.* FROM job_events e JOIN monitor_runs r ON e.job_id=r.id ORDER BY e.id DESC LIMIT 50'''),
              'whitelist': {'denominator': store.one("SELECT count(*) AS n FROM source_registry WHERE config->>'owner_agent'='research-technology'")['n'],
                            'configured': store.one('SELECT count(DISTINCT source_id) AS n FROM monitor_subscriptions WHERE enabled')['n'],
                            'success_in_window': store.one("SELECT count(DISTINCT source_id) AS n FROM monitor_subscriptions WHERE last_success_at>=now()-interval '24 hours'")['n'],
                            'window': 'past 24 hours'},
              'repeated_cycles': store.rows("SELECT monitor_id,count(*) AS completed_cycles FROM monitor_runs WHERE status='completed' GROUP BY monitor_id HAVING count(*)>1"),
              'gaps': ['RSS window is not historical coverage; current empty feeds are not new-paper discovery proof',
                       'ArXiv network/limits and missing GitHub token affect freshness; inspect actual errors',
                       'Positive release replay is actual historical data, not an observed post-start upstream publication',
                       'Deep semantic/model analysis and independent code reproduction are not configured',
                       'Institution/author queries may be ambiguous; entity/IP relations remain evidenced and reviewed separately']}
    runtime = ROOT / 'data/service/runtime.json'
    report['runtime'] = json.loads(runtime.read_text('utf-8')) if runtime.exists() else None
    try:
        import win32com.client
        scheduler = win32com.client.Dispatch('Schedule.Service')
        scheduler.Connect()
        task = scheduler.GetFolder('\\').GetTask('ResearchTechnologyIntelligenceAgent')
        report['scheduled_task'] = {'name': task.Name, 'state': task.State, 'last_result': task.LastTaskResult,
                                    'action': task.Definition.Actions.Item(1).Arguments}
    except Exception as exc:
        report['scheduled_task'] = {'unavailable': type(exc).__name__}
    destination = ROOT / 'data/acceptance' / ('monitor-runtime-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    with destination.open('x', encoding='utf-8') as output:
        json.dump(report, output, ensure_ascii=False, indent=2, default=str)
    print(json.dumps({'record': str(destination), 'counts': report['counts'], 'whitelist': report['whitelist'],
                      'status_counts': {status: sum(m['job_status']==status for m in report['monitor_status']) for status in ('running','queued','retry_wait')},
                      'error_sample': [m['last_error'] for m in report['monitor_status'] if m['last_error']][:5]}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
