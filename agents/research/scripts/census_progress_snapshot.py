"""Read-only census progress, retaining exact outstanding ranges and errors."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from rt_agent import arxiv_monitor,store


def main():
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='15s'")
        campaign = conn.execute("SELECT id,target_start,target_end FROM historical_campaigns WHERE target_start='2024-11-03' AND target_end='2026-11-02' ORDER BY created_at DESC LIMIT 1").fetchone()
        scopes = conn.execute('''SELECT id,category,start_date,end_date,state,generation,
          source_complete,source_total,jsonb_array_length(source_ids) observed_source_ids,
          missing_ids,pending_normalization_ids,date_unverified_ids,scope_mismatch_ids,
          source_reference_missing_ids,post_reference_update_ids,verified_at,last_checked_at,
          last_reconciled_at,error,updated_at FROM submission_census_scopes
          WHERE campaign_id=%s AND parent_id IS NULL ORDER BY category,start_date''', (campaign['id'],)).fetchall()
        tasks = conn.execute('''SELECT q.id,q.state,q.cursor,q.retry_count,q.error,q.heartbeat,
          q.next_run_at,q.payload->>'census_id' census_id FROM pipeline_queue q
          JOIN submission_census_scopes s ON q.identity_key='submission-census:'||s.id
          WHERE q.kind='independent_census' AND s.campaign_id=%s ORDER BY q.next_run_at''', (campaign['id'],)).fetchall()
        recent = conn.execute('''SELECT id,task_id,stage,state,details,created_at FROM pipeline_events
          WHERE stage LIKE 'submission_census%%' ORDER BY id DESC LIMIT 12''').fetchall()
        date_policy = conn.execute('''WITH pages AS (
          SELECT p.scope_id,count(*) total,
            count(*) FILTER(WHERE p.coverage->>'calendar_date_policy'=%s) current
          FROM submission_census_pages p JOIN submission_census_scopes s ON s.id=p.scope_id AND s.generation=p.generation
          WHERE s.campaign_id=%s GROUP BY p.scope_id)
          SELECT s.id,s.state FROM submission_census_scopes s JOIN pages p ON p.scope_id=s.id
          WHERE s.campaign_id=%s AND s.parent_id IS NULL AND p.total=p.current
          ORDER BY s.id''', (arxiv_monitor.DATE_SCOPE_POLICY,campaign['id'],campaign['id'])).fetchall()
        sample_policies = conn.execute('''SELECT category,sample_start,sample_end,state,
          source_evidence->-1->'coverage'->>'calendar_date_policy' date_policy,checked_at
          FROM coverage_audits WHERE campaign_id=%s ORDER BY category,sample_start''', (campaign['id'],)).fetchall()
        observed_at = conn.execute('SELECT now() observed_at').fetchone()['observed_at']
    report = {'campaign': campaign, 'observed_at': observed_at,
      'stored_states': dict(Counter(row['state'] for row in scopes)),
      'source_complete_scopes': sum(row['source_complete'] for row in scopes),
      'required_calendar_date_policy': arxiv_monitor.DATE_SCOPE_POLICY,
      'current_policy_states': dict(Counter(r['state'] for r in date_policy)),
      'current_policy_scope_ids': [r['id'] for r in date_policy],
      'sample_policy_details': sample_policies,
      'required_root_scopes': len(scopes), 'independent_unique_expected_total': None,
      'read_only': True, 'all_ai_coverage_claimed': False,
      'warning': 'Stored progress only; this does not rerun current two-way proofs or establish a complete independent denominator.',
      'tasks_by_state': dict(Counter(row['state'] for row in tasks)),
      'scopes': scopes, 'tasks': tasks, 'recent_events': recent}
    raw = json.dumps(report, ensure_ascii=False, indent=2, default=str).encode('utf-8')
    target = ROOT / 'data/acceptance' / ('census-progress-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + uuid.uuid4().hex[:8] + '.json')
    with target.open('xb') as stream:
        stream.write(raw)
    print(json.dumps({'path': str(target), 'sha256': hashlib.sha256(raw).hexdigest(),
      'observed_at': str(observed_at), 'stored_states': report['stored_states'],
      'source_complete_scopes': report['source_complete_scopes'], 'tasks_by_state': report['tasks_by_state'],
      'current_policy_states': report['current_policy_states'],
      'current_policy_samples': sum(r['date_policy']==arxiv_monitor.DATE_SCOPE_POLICY and r['state']=='verified' for r in sample_policies),
      'reference_refresh_scopes': [r for r in scopes if r['state']=='reference_refresh_needed'],
      'next_refresh_tasks': [r for r in tasks if r['census_id'] in {s['id'] for s in scopes if s['state']=='reference_refresh_needed'}]}, ensure_ascii=False, default=str))


if __name__ == '__main__':
    main()
