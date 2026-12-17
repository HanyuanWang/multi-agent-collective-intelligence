"""Dry default: back up and requeue references using the old 23:59 boundary.

No paper, source page, scope generation, reference IDs or denominator is edited.
Native workers retain old pages and open new generations on their next dispatch.
Manual pauses/cancellations and running claims remain untouched.
"""
import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from psycopg.types.json import Jsonb
from rt_agent import arxiv_monitor, store

PROBE = ROOT / 'data/acceptance/census-boundary-probe-20261103T145353360444Z-3fc44187.json'
PROBE_SHA = 'd050a6aa8c1886af8c4d025e5a42765ed73b314dce693c071da3441118b99a2f'
PROTECTED = {'running', 'paused', 'cancelled', 'canceled'}


def immutable(prefix, value, compressed=False):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, default=str).encode('utf-8')
    payload = gzip.compress(raw, mtime=0) if compressed else raw
    target = ROOT / 'data/acceptance' / (prefix + '-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + uuid.uuid4().hex[:8] + ('.json.gz' if compressed else '.json'))
    with target.open('xb') as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    if target.read_bytes() != payload:
        raise ValueError('Immutable backup integrity check failed; queue remains unchanged')
    return {'path': str(target), 'sha256': hashlib.sha256(payload).hexdigest(), 'bytes': len(payload),
      'uncompressed_sha256': hashlib.sha256(raw).hexdigest()}


def main(apply=False):
    raw = PROBE.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PROBE_SHA:
        raise ValueError('Pinned official source probe integrity check failed')
    probe = json.loads(raw)
    queries = probe['boundary_queries']
    if [q.get('result', {}).get('coverage', {}).get('total_reported') for q in queries] != [0, 1, 1]:
        raise ValueError('Official source boundary counterexample was not validated')
    policy = arxiv_monitor.DATE_SCOPE_POLICY
    with store.connection() as conn:
        if not apply:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='20s'")
        if apply:
            conn.execute('SELECT pg_advisory_xact_lock(1879205)')
        campaign = conn.execute("SELECT id,target_start,target_end FROM historical_campaigns WHERE target_start='2024-11-03' AND target_end='2026-11-02' ORDER BY created_at DESC LIMIT 1").fetchone()
        if not campaign:
            raise ValueError('Exact target campaign does not exist')
        scopes = conn.execute('SELECT * FROM submission_census_scopes WHERE campaign_id=%s ORDER BY id', (campaign['id'],)).fetchall()
        audits = conn.execute('SELECT * FROM coverage_audits WHERE campaign_id=%s ORDER BY id', (campaign['id'],)).fetchall()
        pages = conn.execute('''SELECT p.scope_id,count(*) total,
          count(*) FILTER(WHERE p.coverage->>'calendar_date_policy'=%s) current
          FROM submission_census_pages p JOIN submission_census_scopes s ON s.id=p.scope_id AND s.generation=p.generation
          WHERE s.campaign_id=%s GROUP BY p.scope_id''', (policy,campaign['id'])).fetchall()
        by_scope = {row['scope_id']: row for row in pages}
        legacy_scopes = {s['id'] for s in scopes if
          (by_scope.get(s['id'], {}).get('total',0) and by_scope[s['id']]['total']!=by_scope[s['id']]['current'])
          or (s['source_complete'] and not by_scope.get(s['id'], {}).get('total',0))}
        legacy_audits = {a['id'] for a in audits if a['source_evidence'] and
          a['source_evidence'][-1].get('coverage',{}).get('calendar_date_policy')!=policy}
        tasks = conn.execute('''SELECT q.* FROM pipeline_queue q WHERE
          (q.kind='independent_census' AND q.payload->>'census_id'=ANY(%s)) OR
          (q.kind='coverage_audit' AND q.payload->>'audit_id'=ANY(%s)) ORDER BY q.id''',
          ([s['id'] for s in scopes],[a['id'] for a in audits])).fetchall()
        selected = [q for q in tasks if (q['kind']=='independent_census' and q['payload'].get('census_id') in legacy_scopes)
          or (q['kind']=='coverage_audit' and q['payload'].get('audit_id') in legacy_audits)]
        report = {'checked_at': store.timestamp(), 'dry_run': not apply, 'campaign': campaign,
          'required_policy': policy, 'official_counterexample': {'path':str(PROBE),'sha256':PROBE_SHA},
          'legacy_census_scopes':len(legacy_scopes),'legacy_sample_audits':len(legacy_audits),
          'selected_tasks': [{'id':q['id'],'kind':q['kind'],'state':q['state'],'next_run_at':q['next_run_at']} for q in selected],
          'protected_task_ids':[q['id'] for q in selected if q['state'] in PROTECTED],
          'requeued_task_ids':[], 'source_records_edited':False,'original_pages_deleted':False,
          'source_denominators_edited':False,'source_generations_edited':False,'queue_cursors_edited':False}
        if apply and selected:
            backup = immutable('calendar-revalidation-before',
              {'campaign':campaign,'scopes':scopes,'audits':audits,'tasks':tasks,'source_probe_sha256':PROBE_SHA}, True)
            report['backup']=backup
            for q in selected:
                if q['state'] in PROTECTED:
                    continue
                updated = conn.execute('''UPDATE pipeline_queue SET state='queued',next_run_at=now(),completed_at=NULL
                  WHERE id=%s AND state NOT IN ('running','paused','cancelled','canceled') RETURNING id''', (q['id'],)).fetchone()
                if not updated:
                    continue
                report['requeued_task_ids'].append(q['id'])
                conn.execute('''INSERT INTO pipeline_events(task_id,role,stage,state,details)
                  VALUES(%s,%s,'calendar_boundary_revalidation_requested','queued',%s)''',
                  (q['id'],q['role'],Jsonb({'required_policy':policy,'backup':backup,
                    'original_reference_retained':True,'reason':'Official API probe demonstrates omitted final-minute seconds'})))
    proof = immutable('calendar-revalidation-'+('applied' if apply else 'dry-run'),report)
    print(json.dumps({'proof':proof,'dry_run':not apply,'legacy_census_scopes':len(legacy_scopes),
      'legacy_sample_audits':len(legacy_audits),'requeued_tasks':len(report['requeued_task_ids']),
      'protected_tasks':len(report['protected_task_ids']),'backup':report.get('backup')},ensure_ascii=False),flush=True)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',action='store_true')
    main(parser.parse_args().apply)
