"""Read-only, ID-exact audit of the reviewed PMLR publication-date plan.

No repair, migration, normalization, source refresh, or production write occurs.
Only a new exclusive timestamped acceptance artifact is written.
"""
import copy
import gzip
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from rt_agent import pmlr_date_validation as validation, store

PLAN = ROOT / 'data/acceptance/pmlr-publication-date-dry-run-20261103T133943402456Z-85a42ac5.json'
PLAN_SHA = 'e08b16d28f744c00624025b258245d0b6d44c2ca5a1b9dbd1ebc8abd14b7407b'
APPLY = ROOT / 'data/acceptance/pmlr-publication-date-application-20261103T140225094000Z-b384e1fe.json'
APPLY_SHA = '081e5b58991585b4beea6439662b1f475a59166f0c4be215073328bb536fdb33'
REPEAT = ROOT / 'data/acceptance/pmlr-publication-date-application-20261103T141310642436Z-2c627458.json'
REPEAT_SHA = 'd006435377a1da9129bf5a773ee49132a514b15f58ccfa4445ffb00250215479'


def pinned(path, expected):
    raw = path.read_bytes()
    actual = hashlib.sha256(raw).hexdigest()
    if actual != expected:
        raise ValueError('pinned_input_digest_mismatch:' + path.name)
    return raw


def norm(value):
    if isinstance(value, dict):
        return {k: norm(v) for k, v in value.items()}
    if isinstance(value, list):
        return [norm(v) for v in value]
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    return value


def run():
    started = store.timestamp()
    plan = json.loads(pinned(PLAN, PLAN_SHA))
    application = json.loads(pinned(APPLY, APPLY_SHA))
    repeated = json.loads(pinned(REPEAT, REPEAT_SHA))
    planned = {row['candidate_id']: row for row in plan['accepted_records']}
    if len(planned) != 7350 or len(plan['accepted_records']) != 7350:
        raise ValueError('not_exact_7350_unique_reviewed_ids')
    backup_path = Path(application['backup']['path'])
    backup_raw = pinned(backup_path, application['backup']['sha256'])
    # Full decompression also verifies the gzip CRC/trailer before any claim.
    backup = json.loads(gzip.decompress(backup_raw))
    originals = {row['index_state']['candidate_id']: row for row in backup['source_rows']}
    if len(originals) != 7250 or not set(originals) <= set(planned):
        raise ValueError('wrong_original_backup_id_set')
    if application['plan_sha256'] != PLAN_SHA or backup['plan_sha256'] != PLAN_SHA:
        raise ValueError('application_or_backup_is_not_for_reviewed_plan')
    if repeated['changed'] != 0 or repeated['plan_sha256'] != PLAN_SHA:
        raise ValueError('repeat_application_receipt_not_expected_noop')

    # Requested IDs drive this LEFT JOIN. No weak-status/provider/date filter
    # can silently exclude one of the original 7,350 planned records.
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        conn.execute("SET LOCAL statement_timeout='25s'")
        snapshot = conn.execute('SELECT transaction_timestamp() db_snapshot_at, current_setting(\'transaction_read_only\') transaction_read_only, pg_current_snapshot()::text snapshot').fetchone()
        data = conn.execute('''SELECT requested.id requested_id, c.id candidate_id,
          c.kind,c.candidate_key,c.canonical_url,c.current_metadata_version,
          v.id version_id,v.candidate_id version_candidate_id,v.metadata_hash,v.version_label,
          v.source_url version_source_url,to_jsonb(s) index_state,
          jsonb_build_object('metadata_source',c.metadata->'metadata_source',
            'publication_date',c.metadata->'publication_date',
            'publication_date_precision',c.metadata->'publication_date_precision',
            'publication_date_basis',c.metadata->'publication_date_basis',
            'publication_date_evidence',c.metadata->'publication_date_evidence',
            'citation_issued_date',c.metadata->'citation_issued_date',
            'raw_sha256',c.metadata->'raw_sha256','raw_path',c.metadata->'raw_path',
            'source_url',c.metadata->'source_url') selected_metadata
          FROM unnest(%s::text[]) requested(id)
          LEFT JOIN research_candidates c ON c.id=requested.id
          LEFT JOIN paper_index_state s ON s.candidate_id=c.id
          LEFT JOIN candidate_versions v ON v.id=c.current_metadata_version
          ORDER BY requested.id''', (sorted(planned),)).fetchall()
        original_versions = {row['id']:row for row in conn.execute('''SELECT id,candidate_id,
          metadata_hash,version_label,source_url FROM candidate_versions WHERE id=ANY(%s)''',
          ([row['proof']['metadata_version_id'] for row in planned.values()],)).fetchall()}

    if len(data) != len(planned) or {row['requested_id'] for row in data} != set(planned):
        raise ValueError('query_did_not_return_exact_reviewed_id_set')
    statuses = Counter();cohorts = Counter();failures = Counter();field_changes = Counter()
    result_rows = [];volumes = {};provenance_counts = Counter();proof_shapes=Counter()
    for row in data:
        qid = row['requested_id'];expected = planned[qid];state = row['index_state'] or {}
        meta = row['selected_metadata'];proof = state.get('submission_date_evidence') or {}
        checks = {
            'candidate_exists': row['candidate_id'] == qid,
            'index_exists': state.get('candidate_id') == qid,
            'paper_kind': row['kind'] == 'paper',
            'canonical_url_unchanged': row['canonical_url'] == expected['canonical_url'],
            'candidate_key_unchanged': row['candidate_key'] == expected['candidate_key'],
            'source_is_pmlr': meta.get('metadata_source') == 'pmlr',
            'verified_official_publication': state.get('submission_date_status') == 'verified_official_publication',
            'first_submission_remains_null': state.get('first_submitted_at') is None,
            'publication_day_unchanged': str(state.get('publication_date')) == expected['proof']['publication_date'],
            'index_day_unchanged': str(state.get('index_date')) == expected['proof']['publication_date'],
            'basis_official_publication': state.get('date_basis') == 'official_publication_date',
            'precision_day': state.get('date_precision') == 'day',
            'in_original_target': state.get('target_membership') == 'in_target',
            'metadata_version_unchanged': row['current_metadata_version'] == expected['proof']['metadata_version_id'],
            'metadata_hash_unchanged': row['metadata_hash'] == expected['proof']['metadata_hash'],
            'metadata_version_label_unchanged': row['version_label'] == expected['proof']['metadata_version_label'],
            'version_belongs_to_candidate': row['version_candidate_id'] == qid,
            'version_source_url_matches_paper': row['version_source_url'] == expected['canonical_url'],
        }
        claim = {k: row[k] for k in ('canonical_url', 'current_metadata_version', 'metadata_hash', 'selected_metadata')}
        checks['source_date_claim_digest_unchanged'] = validation.digest(claim) == expected['claim_sha256']
        proof_mismatches = [key for key, value in expected['proof'].items() if proof.get(key) != value]
        checks['current_proof_all_original_fields_match'] = not proof_mismatches
        old_version=original_versions.get(expected['proof']['metadata_version_id'],{})
        checks['original_version_receipt_retained'] = (old_version.get('candidate_id')==qid
            and old_version.get('metadata_hash')==expected['proof']['metadata_hash']
            and old_version.get('version_label')==expected['proof']['metadata_version_label']
            and old_version.get('source_url')==expected['canonical_url'])
        proof_shape='legacy_nested_source_evidence' if isinstance(proof.get('source_evidence'),dict) else 'enriched_primary_proof'
        proof_shapes[proof_shape]+=1
        proof_source=proof.get('source_evidence') if proof_shape=='legacy_nested_source_evidence' else {
            'url':proof.get('source_url'),'raw_path':proof.get('raw_path'),
            'raw_sha256':proof.get('raw_sha256'),'online_publication_date':proof.get('publication_date'),
            'publication_evidence':proof.get('quote')}
        source_error = None
        try:
            volume = validation.volume_evidence(meta.get('publication_date_evidence'))
            checks['raw_primary_header_digest_day_quote_valid'] = True
            checks['paper_exact_abs_anchor_present'] = volume['paper_links'].get(row['canonical_url']) == expected['proof']['paper_membership_locator']
            checks['source_url_raw_sha_header_match_plan'] = all(volume[key] == expected['proof'][key] for key in ('source_url','raw_sha256','raw_path','quote','publication_date','locator'))
            volume_key = volume['source_url']
            if volume_key not in volumes:
                volumes[volume_key] = {k: v for k, v in volume.items() if k != 'paper_links'}
                volumes[volume_key]['planned_records_checked'] = 0
            volumes[volume_key]['planned_records_checked'] += 1
        except (ValueError,KeyError,TypeError,OSError) as exc:
            source_error = str(exc)
            checks['raw_primary_header_digest_day_quote_valid'] = False
            checks['paper_exact_abs_anchor_present'] = False
            checks['source_url_raw_sha_header_match_plan'] = False
        try:
            proof_volume=validation.volume_evidence(proof_source)
            checks['current_index_proof_primary_source_matches_original']=all(
                proof_volume[key]==expected['proof'][key]
                for key in ('source_url','raw_sha256','raw_path','quote','publication_date','locator'))
            checks['current_index_proof_source_has_exact_paper_membership']=(
                proof_volume['paper_links'].get(row['canonical_url'])==expected['proof']['paper_membership_locator'])
        except (ValueError,KeyError,TypeError,OSError) as exc:
            checks['current_index_proof_primary_source_matches_original']=False
            checks['current_index_proof_source_has_exact_paper_membership']=False
            source_error=(source_error+'; ' if source_error else '')+'current_index_proof:'+str(exc)
        proof_receipt_present=proof.get('metadata_version_id') is not None and proof.get('metadata_hash') is not None
        checks['proof_version_receipt_matches_current_if_present']=(not proof_receipt_present or
            (proof['metadata_version_id']==row['current_metadata_version'] and proof['metadata_hash']==row['metadata_hash']))

        cohort = 'applied_7250_full_original_backup' if qid in originals else 'previously_skipped_100'
        cohorts[cohort] += 1
        # The reviewed plan's validate() required None first-submission and an
        # existing exact day; only the 7,250 actually updated rows have a full
        # pre-application index backup. Make this evidentiary difference clear.
        original_date_source = 'full_pre_application_index_backup' if qid in originals else 'reviewed_dry_plan_validated_preconditions'
        original_dates = {'first_submitted_at': None, 'publication_date': expected['proof']['publication_date'],
                          'index_date': expected['proof']['publication_date'],
                          'date_basis': 'official_publication_date', 'date_precision': 'day'}
        non_date_changes = []
        if qid in originals:
            original = originals[qid]['index_state']
            original_dates = {key: original.get(key) for key in (
                'first_submitted_at','publication_date','index_date','date_basis','date_precision',
                'latest_version_at','date_lower_bound','date_upper_bound')}
            for key, value in original_dates.items():
                checks['backup_date_field_unchanged:' + key] = state.get(key) == value
            # Timestamp display offsets differ through jsonb/current DB session;
            # compare them semantically rather than as serialized strings.
            for key, value in original.items():
                if key in ('submission_date_status','submission_date_evidence'):
                    continue
                current = state.get(key)
                if key.endswith('_at') and value is not None and current is not None:
                    try:
                        same = datetime.fromisoformat(value).astimezone(timezone.utc) == datetime.fromisoformat(current).astimezone(timezone.utc)
                    except ValueError:
                        same = value == current
                else:
                    same = value == current
                if not same:
                    non_date_changes.append(key);field_changes[key] += 1
            checks['source_date_fields_match_full_original_backup']=meta==originals[qid]['selected_metadata']
        provenance = ('reviewed_backfill' if proof.get('reviewed_plan_sha256') == PLAN_SHA else
                      'legacy_nested_primary_proof' if proof_shape=='legacy_nested_source_evidence' else
                      'later_enriched_primary_proof_with_new_metadata_receipt')
        provenance_counts[provenance] += 1
        failed = [key for key, passed in checks.items() if not passed]
        permitted_history_differences={'metadata_version_unchanged','metadata_hash_unchanged',
            'source_date_claim_digest_unchanged','current_proof_all_original_fields_match',
            'backup_date_field_unchanged:date_lower_bound','backup_date_field_unchanged:date_upper_bound'}
        date_failures=[key for key in failed if key not in permitted_history_differences]
        bounds=[state.get('date_lower_bound'),state.get('date_upper_bound')]
        checks['bounds_are_null_or_exact_verified_day']=all(value in (None,expected['proof']['publication_date']) for value in bounds)
        if not checks['bounds_are_null_or_exact_verified_day']:date_failures.append('bounds_are_null_or_exact_verified_day')
        failures.update(failed);statuses[state.get('submission_date_status')] += 1
        result_rows.append({
            'candidate_id':qid,'canonical_url':row['canonical_url'],'cohort':cohort,
            'status':state.get('submission_date_status'),'passed':not date_failures,
            'strict_unchanged_passed':not failed,'date_evidence_failures':date_failures,'checks':checks,
            'failed_checks':failed,'proof_mismatched_fields':proof_mismatches,'source_error':source_error,
            'original_date_evidence':original_date_source,'original_dates':original_dates,
            'current_dates':{key:state.get(key) for key in original_dates},
            'current_target_membership':state.get('target_membership'),
            'current_metadata_version':row['current_metadata_version'],'current_metadata_hash':row['metadata_hash'],
            'original_claim_sha256':expected['claim_sha256'],'current_claim_sha256':validation.digest(claim),
            'primary_source_url':proof.get('source_url'),'primary_raw_sha256':proof.get('raw_sha256'),
            'primary_quote':proof.get('quote'),'paper_membership_locator':proof.get('paper_membership_locator'),
            'current_proof_sha256':validation.digest(proof),'verification_provenance':provenance,
            'current_index_proof_shape':proof_shape,'current_index_proof':proof,
            'current_proof_metadata_receipt_present':proof_receipt_present,
            'explicit_membership_locator_present_in_current_index_proof':isinstance(proof.get('paper_membership_locator'),dict),
            'verification_performed_at':proof.get('verification_performed_at'),
            'other_index_fields_changed_since_backup':non_date_changes,
        })

    report = {
        'schema_version':'pmlr-fixed-plan-id-exact-audit-1','started_at':started,'checked_at':store.timestamp(),
        'read_only':True,'production_writes':0,'network_requests':0,'db_snapshot':norm(snapshot),
        'plan_path':str(PLAN),'plan_sha256':PLAN_SHA,'plan_checked_at':plan['checked_at'],
        'application_receipt':{'path':str(APPLY),'sha256':APPLY_SHA,'changed':application['changed'],'skipped':application['skipped']},
        'idempotency_receipt':{'path':str(REPEAT),'sha256':REPEAT_SHA,'changed':repeated['changed'],'skipped':repeated['skipped']},
        'full_original_backup':{'path':str(backup_path),'sha256':application['backup']['sha256'],'rows':len(originals),'gzip_crc_verified':True},
        'expected_ids':len(planned),'returned_ids':len(data),'id_set_exact':True,
        'planned_id_set_sha256':validation.digest(sorted(planned)),
        'backed_up_7250_id_set_sha256':validation.digest(sorted(originals)),
        'previously_skipped_100_ids':sorted(set(planned)-set(originals)),
        'cohort_counts':dict(cohorts),'date_status_counts':dict(statuses),'verification_provenance_counts':dict(provenance_counts),
        'current_index_proof_shape_counts':dict(proof_shapes),'original_version_receipts_found':len(original_versions),
        'verified_primary_volumes':len(volumes),'primary_volumes':list(volumes.values()),
        'passed_records':sum(row['passed'] for row in result_rows),
        'failed_records':sum(not row['passed'] for row in result_rows),
        'failed_check_counts':dict(failures),'other_index_field_change_counts':dict(field_changes),
        'strict_unchanged_passed_records':sum(row['strict_unchanged_passed'] for row in result_rows),
        'date_evidence_failure_counts':dict(Counter(f for row in result_rows for f in row['date_evidence_failures'])),
        'passed':all(row['passed'] for row in result_rows),'records':result_rows,
        'interpretation':'Strict unchanged checks and current primary-date validity are separate. New metadata receipts and null-to-exact-day bounds are disclosed, not treated as invented publication dates. Legacy nested source proof is verified against actual cached primary header and exact original paper membership; it does not itself carry an enriched metadata receipt or explicit abs locator.',
        'scope_boundary':'Only these 7,350 original PMLR plan IDs are audited. Date is the explicitly stated publisher whole-volume online publication day, not an invented arXiv first submission or paper-version date. The 100 originally skipped IDs lack an apply-time full-row backup; their original exact day and null first submission are evidenced by the immutable reviewed validator plan preconditions. Other changes after the backup are reported, not attributed to this audit. This proves no global AI corpus completeness.',
    }
    path, sha = validation._new_json('pmlr-fixed-plan-exact-audit', report)
    return {'record':str(path),'sha256':sha,'checked_at':report['checked_at'],'db_snapshot':report['db_snapshot'],
            **{key:report[key] for key in ('expected_ids','returned_ids','cohort_counts','date_status_counts','verification_provenance_counts','current_index_proof_shape_counts','original_version_receipts_found','verified_primary_volumes','passed_records','failed_records','strict_unchanged_passed_records','date_evidence_failure_counts','failed_check_counts','other_index_field_change_counts','passed')}}


if __name__ == '__main__':
    print(json.dumps(run(),ensure_ascii=False,default=str),flush=True)
