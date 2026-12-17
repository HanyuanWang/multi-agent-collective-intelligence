"""Back up and prioritize existing full-scope reference discrepancy tasks.

Only queue priority/due time changes. No source-ID injection, denominator edits,
new restricted-ID queries, manual-pause override or source-state changes.
"""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT),str(ROOT/'scripts')]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from psycopg.types.json import Jsonb
from rt_agent import store
from revalidate_calendar_boundaries import immutable


def main(apply=False):
    with store.connection() as conn:
        if not apply:conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='10s'")
        rows=conn.execute('''SELECT to_jsonb(s) scope,to_jsonb(q) task
          FROM submission_census_scopes s JOIN historical_campaigns c ON c.id=s.campaign_id
          JOIN pipeline_queue q ON q.kind='independent_census' AND q.payload->>'census_id'=s.id
          WHERE c.target_start='2024-11-03' AND c.target_end='2026-11-02'
          AND (jsonb_array_length(s.source_reference_missing_ids)>0 OR jsonb_array_length(s.post_reference_update_ids)>0)
          ORDER BY s.id''').fetchall()
        report={'checked_at':store.timestamp(),'dry_run':not apply,'scopes':rows,
          'source_records_modified':False,'source_denominators_modified':False,
          'query_scope_restricted_to_known_ids':False,'updated_queue_ids':[]}
        if apply and rows:
            report['backup']=immutable('reference-gap-priority-before',report,True)
            for row in rows:
                q=row['task']
                if q['state'] in ('running','paused','cancelled','canceled'):continue
                payload=dict(q['payload'],priority='user_requested',priority_reason='Full independent scope re-enumeration after date-boundary discrepancy')
                changed=conn.execute('''UPDATE pipeline_queue SET payload=%s,next_run_at=now(),
                  state='queued',completed_at=NULL WHERE id=%s
                  AND state NOT IN ('running','paused','cancelled','canceled') RETURNING id''',
                  (Jsonb(payload),q['id'])).fetchone()
                if changed:
                    report['updated_queue_ids'].append(q['id'])
                    conn.execute('''INSERT INTO pipeline_events(task_id,role,stage,state,details)
                      VALUES(%s,'historical','reference_gap_full_scope_prioritized','queued',%s)''',
                      (q['id'],Jsonb({'source_ids_not_injected':True,'backup':report['backup']})))
    proof=immutable('reference-gap-priority-'+('applied' if apply else 'dry-run'),report)
    print(json.dumps({'proof':proof,'selected_scopes':len(rows),'updated_tasks':len(report['updated_queue_ids'])},ensure_ascii=False),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--apply',action='store_true')
    main(parser.parse_args().apply)
