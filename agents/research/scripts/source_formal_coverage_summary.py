"""Read-only final-source snapshot; never turns local totals into all-AI coverage.

Run after native existing-date repair and its children settle. Early runs are
saved explicitly as pending. No source/network request or database write occurs.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT), str(ROOT / 'scripts')]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from rt_agent import bulk_snapshot_scan as scanner, store
from rt_agent.snapshot_proof import complete_receipt
from rt_agent.taxonomy import taxonomy
from audit_target_date_quality import BASE, VERIFIED

REPAIR_TASK = '3adcbcf3f7024469b707a332b5debd3e'
PRIMARY = ROOT / 'data/acceptance/snapshot-index-verification-20261103T133100224827Z.json'
PRIMARY_SHA = 'bbb2e7b6cd0c4577fcc6fd8da98e01bac8a251f560527e3ea465fb46c74de01b'
TAIL_PLAN = ROOT / 'data/acceptance/snapshot-tail-plan-20261103T112501025005Z.json'
TAIL_PLAN_SHA = '82b15039b51421685c7b26987ca0a2654acf7c9d5c8f28f7808f19b32fb7db08'
HTTP = ROOT / 'data/acceptance/workbench-final-http-profile-20261103T131141232913Z-ed41f2a9.json'
HTTP_SHA = '104603a86bb3e55e10454f53d4acc6f2cce45fe3831fa657db93fefc3b922227'
UI = ROOT / 'data/acceptance/gim-ui-2026-11-03T13-11-58-396Z/result.json'
UI_SHA = '5ed3c15f9bd2b6e206600d8ed851b2bd9fab6f71b68a18d1af2fd8c729db086a'
TERMINAL = {'completed', 'completed_with_gaps', 'failed', 'dead_letter', 'cancelled', 'canceled', 'needs_review'}


def sha(raw): return hashlib.sha256(raw).hexdigest()


def artifact(path, expected=None):
    raw = path.read_bytes(); digest = sha(raw)
    if expected and digest != expected: raise ValueError('Pinned source artifact SHA differs: ' + str(path))
    value = json.loads(raw)
    return value, {'path': str(path), 'sha256': digest, 'checked_at': value.get('checked_at') or value.get('planned_at')}


def exact_selected_ids(conn, proof, asset):
    """Compare only the original316572 selected IDs, not550 source queries."""
    path = scanner._approved((proof.get('source_inventory') or {})['path'])
    expected_scope = proof['scan']['cursor']['target_scope']
    source_hash = hashlib.sha256(); source_count = 0
    with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=10) as source:
        meta = dict(source.execute('SELECT key,value FROM scan_meta'))
        if (meta.get('archive_sha256') != asset['archive_sha256'] or meta.get('scan_complete') != 'true'
            or json.loads(meta['scope']) != expected_scope):
            raise ValueError('Original source-ID inventory receipt/scope changed')
        for (identifier,) in source.execute('SELECT arxiv_id FROM matched_ids ORDER BY arxiv_id'):
            source_hash.update(identifier.encode() + b'\n'); source_count += 1
    ledger_hash = hashlib.sha256(); ledger_count = 0
    with conn.cursor(name='source_summary_' + uuid.uuid4().hex) as cursor:
        cursor.execute('SELECT arxiv_id FROM bulk_snapshot_record_ids WHERE snapshot_id=%s ORDER BY arxiv_id', (asset['id'],))
        for row in cursor:
            ledger_hash.update(row['arxiv_id'].encode() + b'\n'); ledger_count += 1
    expected = proof['source_identity_comparison']['selected_ledger_ids']
    return {'expected_selected_ids': expected, 'current_selected_ledger_ids': ledger_count,
        'source_inventory_ids': source_count, 'sorted_source_ids_sha256': source_hash.hexdigest(),
        'sorted_selected_ledger_ids_sha256': ledger_hash.hexdigest(),
        'exact_source_id_set_unchanged': source_count == ledger_count == expected
            and source_hash.digest() == ledger_hash.digest(),
        'independent550_census_requeried': False}


def target_counts(conn):
    rows = conn.execute(BASE + '''SELECT
      CASE WHEN t.candidate_key LIKE 'arxiv:%%' THEN 'arxiv' ELSE 'non_arxiv' END AS provider,
      t.submission_date_status,
      CASE WHEN s.candidate_id IS NOT NULL THEN s.relevance
        WHEN COALESCE(c.metadata->'categories','[]'::jsonb) ?| %s::text[] THEN 'core_in_scope'
        ELSE 'undetermined' END AS relevance,
      count(*) AS n,
      count(*) FILTER(WHERE a.kind='paper' AND v.document->>'content_status' IN ('fulltext_acquired','full_text','fulltext')) AS fulltext,
      count(*) FILTER(WHERE a.kind='paper' AND v.document->>'content_status' IN ('fulltext_acquired','full_text','fulltext')
        AND v.extraction->>'analysis_status' IN ('complete','completed','deep_analysis_complete','technical_analysis_complete')
        AND v.extraction->'coverage'->>'deep_analysis_complete'='true'
        AND COALESCE(v.document->'coverage'->>'truncated','false')<>'true') AS deep_analysis
      FROM target t JOIN research_candidates c ON c.id=t.id
      LEFT JOIN paper_index_state s ON s.candidate_id=c.id
      LEFT JOIN research_artifacts a ON a.id=c.artifact_id
      LEFT JOIN artifact_versions v ON v.id=a.current_version
      GROUP BY 1,2,3 ORDER BY 1,2,3''',
      (list(taxonomy()['core_categories']),)).fetchall()
    total = sum(row['n'] for row in rows)
    qualified = sum(row['n'] for row in rows if row['relevance'] in ('core_in_scope', 'matched_ai'))
    verified = sum(row['n'] for row in rows if row['submission_date_status'] in VERIFIED)
    qualified_verified = sum(row['n'] for row in rows if row['relevance'] in ('core_in_scope', 'matched_ai')
        and row['submission_date_status'] in VERIFIED)
    return {'metadata_target_papers': total, 'target_dates_verified': verified,
        'target_dates_provisional_or_unknown': total - verified, 'AI_qualified_papers': qualified,
        'AI_qualified_with_verified_dates': qualified_verified,
        'AI_qualified_with_provisional_dates': qualified - qualified_verified,
        'AI_relevance_pending_papers': total - qualified,
        'target_fulltext_papers': sum(row['fulltext'] for row in rows),
        'target_deep_analysis_complete_papers': sum(row['deep_analysis'] for row in rows),
        'groups_by_provider_date_status_and_relevance': rows,
        'count_semantics': 'Canonical paper identities only, resolved aliases excluded. AI-qualified metadata and date-verified AI-qualified records are separate counts. Undetermined metadata is retained; these totals are not source denominators.'}


def run(task_id=REPAIR_TASK):
    original, primary_link = artifact(PRIMARY, PRIMARY_SHA)
    plan, plan_link = artifact(TAIL_PLAN, TAIL_PLAN_SHA)
    http, http_link = artifact(HTTP, HTTP_SHA); ui, ui_link = artifact(UI, UI_SHA)
    proof = original['proof']; read_errors = []
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='30000ms'")
        conn.execute("SET LOCAL work_mem='64MB'")
        snapshot_time = conn.execute('SELECT transaction_timestamp() AS t').fetchone()['t']
        repair = conn.execute('SELECT * FROM pipeline_queue WHERE id=%s', (task_id,)).fetchone()
        if not repair or repair['kind'] != 'snapshot_existing_date_repair':
            raise ValueError('Expected native date-repair task is missing')
        payload, cursor = repair['payload'], repair['cursor']; sid = payload['snapshot_id']
        asset = conn.execute('SELECT * FROM bulk_snapshot_assets WHERE id=%s', (sid,)).fetchone()
        campaign = conn.execute('SELECT * FROM historical_campaigns WHERE id=%s', (payload['campaign_id'],)).fetchone()
        scan = conn.execute('SELECT * FROM bulk_snapshot_scans WHERE id=%s', (proof['scan']['id'],)).fetchone()
        manifest_path = scanner._approved(payload['manifest_path']); raw_manifest = manifest_path.read_bytes()
        if sha(raw_manifest) != payload['manifest_sha256']: raise ValueError('Frozen repair manifest SHA differs')
        manifest = json.loads(raw_manifest)
        selected = exact_selected_ids(conn, proof, asset)
        counts = target_counts(conn)
        tails = conn.execute('''SELECT t.partition_id,t.category,t.source_snapshot_time,t.created_at AS mapping_created_at,
          p.metadata_prefix,p.start_datestamp,p.end_datestamp,p.state,p.pagination_complete,p.parse_failures,
          p.error,p.cursor,p.last_response_date,p.completed_at FROM snapshot_oai_tails t
          JOIN historical_partitions p ON p.id=t.partition_id WHERE t.campaign_id=%s AND t.snapshot_id=%s
          ORDER BY t.category''', (campaign['id'], sid)).fetchall()
        tail_ids = [row['partition_id'] for row in tails]
        tail_queue = conn.execute('''WITH affected AS (
          SELECT id FROM pipeline_queue WHERE role='normalization' AND payload->>'partition_id'=ANY(%s)
          UNION SELECT q.id FROM harvest_pages h JOIN pipeline_queue q ON q.role='normalization'
            AND q.payload->>'page_id'=h.id WHERE h.partition_id=ANY(%s))
          SELECT q.kind,q.state,count(*) n FROM affected a JOIN pipeline_queue q ON q.id=a.id GROUP BY q.kind,q.state''',
          (tail_ids, tail_ids)).fetchall()
        source_queue = conn.execute("SELECT kind,state,count(*) n FROM pipeline_queue WHERE payload->>'job_id'=%s AND kind='bulk_metadata_page' GROUP BY kind,state", (scan['id'],)).fetchall()
        children = conn.execute("SELECT id,kind,state,error,cursor FROM pipeline_queue WHERE payload->>'job_id'=%s AND kind='bulk_metadata_page' ORDER BY id", (payload['job_id'],)).fetchall()
        record_child = conn.execute('SELECT id,kind,state,error,cursor FROM pipeline_queue WHERE id=%s', (cursor.get('record_repair_task_id'),)).fetchone() if cursor.get('record_repair_task_id') else None
        raw_normalization = conn.execute("SELECT id,kind,state,error,cursor FROM pipeline_queue WHERE payload->>'record_repair_task_id'=%s", (record_child['id'],)).fetchall() if record_child else []
        own_job = conn.execute('SELECT id,status,stage,scope,checkpoint,error,last_success_at FROM research_jobs WHERE id=%s', (payload['job_id'],)).fetchone()
        census = conn.execute('''SELECT parent_id IS NULL AS is_root,state,source_complete,
          count(*) n,count(*) FILTER(WHERE source_total IS NOT NULL) known_totals,
          sum(source_total) FILTER(WHERE source_total IS NOT NULL) AS sum_known_source_totals,
          min(last_checked_at) oldest_source_check,max(last_checked_at) latest_source_check
          FROM submission_census_scopes WHERE campaign_id=%s GROUP BY is_root,state,source_complete ORDER BY is_root,state,source_complete''', (campaign['id'],)).fetchall()
        proceedings = conn.execute('''SELECT h.id,h.provider,h.scope,h.last_synced_at,q.state,q.error,q.cursor,
          (SELECT count(*) FROM proceedings_pages p WHERE p.harvest_id=h.id) AS saved_pages,
          (SELECT count(*) FROM pipeline_queue n WHERE n.role='normalization' AND n.payload->>'job_id'=h.id AND n.state<>'completed') AS pending_normalization
          FROM proceedings_harvests h JOIN pipeline_queue q ON q.id=h.id ORDER BY h.provider,h.id''').fetchall()
        # Ledger state only: do not re-run or fetch the550 independent scopes.
        audits = conn.execute('SELECT state,count(*) n FROM coverage_audits WHERE campaign_id=%s GROUP BY state ORDER BY state', (campaign['id'],)).fetchall()
    asset_fields = ('id', 'state', 'archive_sha256', 'archive_bytes', 'member_name', 'member_uncompressed_bytes', 'member_crc32')
    scan_fields = ('id', 'snapshot_id', 'state', 'line_number', 'total_records', 'matched_records', 'unknown_date_records', 'unparsed_records', 'duplicate_records')
    scope = proof['scan']['cursor']['target_scope']
    configured_categories = sorted(set(campaign['config'].get('core', []) + campaign['config'].get('cross', []) + campaign['config'].get('science', [])))
    guards = {'asset_receipt_complete': complete_receipt(asset),
        'asset_pointer_and_receipt_match_primary_proof': all(asset.get(key) == proof['asset'].get(key) for key in asset_fields),
        'scan_pointer_and_checkpoint_match_primary_proof': bool(scan and all(scan.get(key) == proof['scan'].get(key) for key in scan_fields)),
        'campaign_dates_categories_and_asset_match': campaign['config'].get('bulk_bootstrap_asset') == sid
          and str(campaign['target_start']) == scope['start_date'] and str(campaign['target_end']) == scope['end_date']
          and configured_categories == sorted(scope['categories']),
        'repair_asset_and_frozen_manifest_match': payload['archive_sha256'] == asset['archive_sha256']
          and manifest['snapshot_id'] == sid and manifest['archive_sha256'] == asset['archive_sha256']
          and manifest['campaign_id'] == campaign['id'] and len(manifest['targets']) == 1167,
        'exact_original_selected_ID_set_unchanged': selected['exact_source_id_set_unchanged'],
        'exact22_tail_partition_pointers_match_frozen_plan': plan['snapshot_id'] == sid
          and set(plan['partition_ids']) == set(tail_ids) and len(tail_ids) == proof['expected_partitions'] == 22,
        'tail_categories_dates_and_native_completion_match': len({row['category'] for row in tails}) == 22
          and {row['category'] for row in tails} == set(scope['categories']) and all(row['metadata_prefix'] == 'arXivRaw'
          and str(row['start_datestamp']) <= proof['tail_from'] and str(row['end_datestamp']) >= proof['tail_through']
          and row['state'] == 'completed' and row['pagination_complete'] and not row['parse_failures'] for row in tails),
        'original_source_and_tail_metadata_children_completed': all(row['state'] == 'completed' for row in source_queue + tail_queue)
          and sum(row['n'] for row in source_queue) == sum(row['n'] for row in proof['handoff_queue'] if row['kind'] == 'bulk_metadata_page')
          and sum(row['n'] for row in tail_queue) == sum(row['n'] for row in proof['tail_normalization_queue'])}
    source_valid = bool(original.get('snapshot_index_validated') and original.get('snapshot_and_tail_acquisition_validated') and proof.get('passed') and all(guards.values()))
    eof = cursor.get('member_byte_offset') == asset['member_uncompressed_bytes'] and cursor.get('line_number') == proof['scan']['line_number']
    pending_children = [row for row in children + raw_normalization + ([record_child] if record_child else []) if row['state'] not in TERMINAL]
    ready = bool(eof and cursor.get('phase') == 'completed' and repair['state'] in ('completed', 'completed_with_gaps') and not pending_children)
    roots = [row for row in census if row['is_root']]
    root_total = sum(row['n'] for row in roots); source_complete = sum(row['n'] for row in roots if row['source_complete'])
    known_totals = sum(row['known_totals'] for row in roots)
    # Categories overlap, and source-complete enumeration is not the same as
    # reconciled source identities. Even550 reported counts cannot be summed
    # into a unique-paper denominator.
    reported_scope_sum = sum(row['sum_known_source_totals'] or 0 for row in roots)
    return {'checked_at': store.timestamp(), 'database_snapshot_at': snapshot_time,
        'result': 'FINAL_READ_ONLY_SUMMARY_WITH_GLOBAL_COVERAGE_GAPS' if ready else 'PENDING_NATIVE_DATE_REPAIR',
        'ready_for_final_date_repair_summary': ready, 'target': {'start': str(campaign['target_start']), 'end': str(campaign['target_end'])},
        'live_target_counts': counts,
        'configured_arxiv_source_acquisition': {'validated_from_pinned_proof_and_current_pointers': source_valid,
            'primary_proof': primary_link, 'primary_proof_checked_at': original['checked_at'],
            'tail_plan_proof': plan_link, 'guard_checks': guards, 'selected_ID_set_comparison': selected,
            'snapshot_asset': {key: asset[key] for key in asset_fields}, 'original_scan': {key: scan[key] for key in scan_fields},
            'source_queue': source_queue, 'tail_queue': tail_queue, 'current_tail_partitions': tails,
            'source_denominator_boundary': '316572 refers only to the pinned configured archive/category/window source-ID set, not all AI research or all research organizations.'},
        'existing_date_repair': {'task_id': repair['id'], 'state': repair['state'], 'phase': cursor.get('phase'),
            'job_id': payload['job_id'], 'job': own_job, 'task_error': repair['error'], 'cursor': cursor,
            'native_source_EOF_reached': eof, 'expected_source_lines': proof['scan']['line_number'],
            'expected_source_member_bytes': asset['member_uncompressed_bytes'], 'frozen_existing_targets': len(manifest['targets']),
            'frozen_manifest_path': str(manifest_path), 'frozen_manifest_sha256': payload['manifest_sha256'],
            'metadata_children': children, 'record_repair_child': record_child,
            'record_repair_normalization_children': raw_normalization, 'pending_child_count': len(pending_children)},
        'independent_submitted_date_census': {'required_root_scopes': 550, 'actual_root_scopes': root_total,
            'source_complete_roots': source_complete, 'source_total_known_roots': known_totals,
            'source_total_unknown_roots': root_total - known_totals,
            'sum_reported_scope_totals_not_unique': reported_scope_sum,
            'independent_source_total': None, 'independent_unique_source_total': None,
            'ledger_groups': census, 'stratified_audit_state_counts': audits,
            'reverification_or_network_fetch_performed': False,
            'source_total_note': 'Reported category/month counts are a scope sum only. Unique submitted-date source enumeration and cross-category identity reconciliation are unfinished; the unique denominator remains unknown.'},
        'formal_publication_native_manifests': {'native_harvests': proceedings,
            'boundary': 'Saved state of declared manifests only; not proof that whole PMLR/ACL/provider histories or all formal publications are covered.'},
        'linked_validation_artifacts': {'HTTP': {**http_link, 'kind': 'past_read_only_HTTP_profile_not_current_counts'},
            'Edge': {**ui_link, 'result': ui.get('result'), 'passed_checks': sum(bool(row['passed']) for row in ui.get('checks', [])),
                'kind': 'past_known_sample_and_UI_validation_not_global_coverage'}},
        'boundaries': {'global_AI_coverage_verified': False,
            'global_coverage_reason': 'Independent550-scope source census/denominator and broader organization, author, formal-source and code inventories remain separate verification requirements.',
            'GIM_known_positive_outputs': 4, 'GIM_organization_total_denominator': None,
            'GIM_complete_organization_coverage_verified': False, 'fulltext_acquisition_is_deep_analysis': False,
            'author_reported_experiments_are_platform_reproductions': False,
            'read_only_snapshot_is_not_a_new_source_fetch': True},
        'read_errors': read_errors, 'production_database_mutations': 0, 'network_requests': 0, 'model_calls': 0}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('--task-id', default=REPAIR_TASK)
    parser.add_argument('--require-final', action='store_true'); args = parser.parse_args()
    report = run(args.task_id)
    target = ROOT / 'data/acceptance' / ('source-formal-coverage-summary-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    with target.open('x', encoding='utf-8') as output: json.dump(report, output, ensure_ascii=False, indent=2, default=str)
    print(json.dumps({'record': str(target), 'record_sha256': sha(target.read_bytes()), 'result': report['result'],
        'counts': report['live_target_counts'], 'source_acquisition_validated': report['configured_arxiv_source_acquisition']['validated_from_pinned_proof_and_current_pointers'],
        'repair_state': report['existing_date_repair']['state'], 'repair_phase': report['existing_date_repair']['phase'],
        'native_EOF': report['existing_date_repair']['native_source_EOF_reached'],
        'pending_children': report['existing_date_repair']['pending_child_count'],
        'global_AI_coverage_verified': False}, ensure_ascii=False, default=str), flush=True)
    raise SystemExit(2 if args.require_final and not report['ready_for_final_date_repair_summary'] else 0)
