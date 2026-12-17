"""Validate one reviewed, source-bounded duplicate anomaly without hiding it.

No database writes occur here. The caller supplies current DB receipts and an
explicit campaign reference. Both immutable audit files are pinned by SHA256;
every original native record header and locator is independently checked again.
Acceptance acknowledges only these pre-2007 repeats outside the target window.
"""
import hashlib
import json
from pathlib import Path
from .storage_paths import stored_path, bulk_root
import re

from .snapshot_proof import complete_receipt

HEADER_SHA256 = '7b2d94917072db0459b570bc26864cf63f3683dcadb9b4345ca05ba626777a21'
ORIGINAL_SHA256 = 'fbcd43e4e3ca72fde5e21d043048632e5aed1150f15d82e92581412b60c99543'
ARCHIVE_SHA256 = 'dcaa03258d7f1767520d4c73d0d3a1577712bc7073b69c07778a5833dc6f5795'
SNAPSHOT_ID = 'cornell-arxiv-v310'
SCAN_ID = 'c00e340b914b483ab5a3fb6afd606612'
MEMBER_CRC32 = 1152256003
SOURCE_LINES = 3233620
SOURCE_UNIQUE = 3233527
SELECTED_UNIQUE = 316572
DUPLICATE_LINES = 93
GROUPS = 81
ACCEPTANCE_ROOT = Path(__file__).resolve().parents[1] / 'data/acceptance'
BULK_ROOT = bulk_root()
NATIVE_FIELDS = ('raw_source_id', 'normalized_arxiv_id', 'line_number', 'member_byte_offset',
    'raw_record_bytes', 'raw_record_sha256', 'native_v1_created', 'v1_date_utc', 'categories',
    'title', 'native_version_history', 'source_url', 'snapshot_asset_id', 'archive_sha256', 'member')


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _scope(value):
    _require(isinstance(value, dict), 'scope_object_required')
    categories = value.get('categories')
    _require(isinstance(categories, list) and all(isinstance(c, str) for c in categories)
             and len(categories) == len(set(categories)), 'scope_categories_invalid')
    return {'categories': sorted(categories), 'start_date': str(value.get('start_date')),
            'end_date': str(value.get('end_date'))}


def _pinned(path, digest):
    value = stored_path(path).resolve(strict=True)
    root = ACCEPTANCE_ROOT.resolve()
    _require(value.is_relative_to(root) and value != root and value.is_file(), 'review_path_outside_acceptance')
    _require(value.stat().st_size <= 2_000_000, 'review_file_exceeds_bound')
    content = value.read_bytes()
    _require(hashlib.sha256(content).hexdigest() == digest, 'review_file_digest_mismatch')
    return value, json.loads(content)


def _validate_report(asset, scan, scope, report, original):
    """Pure content/receipt validator; files are authenticated by review()."""
    from . import bulk_snapshot_scan as scanner
    _require(complete_receipt(asset), 'complete_archive_receipt_required')
    _require(asset['id'] == SNAPSHOT_ID and asset['archive_sha256'] == ARCHIVE_SHA256
             and asset['member_crc32'] == MEMBER_CRC32, 'reviewed_archive_identity_mismatch')
    _require(scan['id'] == SCAN_ID and scan['snapshot_id'] == asset['id']
             and scan['state'] == 'completed_with_gaps', 'global_scan_anomaly_must_remain_visible')
    _require(not scan['unparsed_records'] and not scan['unknown_date_records'], 'unrelated_scan_gaps_cannot_be_acknowledged')
    expected_scope = _scope(scope)
    _require(expected_scope['start_date'] == '2024-11-03' and expected_scope['end_date'] == '2026-11-02', 'unreviewed_target_dates')
    manifest_scope = {'categories': asset['source_manifest']['target_categories'],
                      'start_date': asset['source_manifest']['target_start'], 'end_date': asset['source_manifest']['target_end']}
    _require(_scope(manifest_scope) == expected_scope == _scope(scan['cursor']['target_scope']) == _scope(report['target_scope'])
             == _scope(original['target_scope']), 'review_scope_mismatch')
    _require(scan['total_records'] == scan['line_number'] == scan['cursor']['line_number'] == SOURCE_LINES
             and scan['matched_records'] == SELECTED_UNIQUE and scan['duplicate_records'] == DUPLICATE_LINES
             and scan['cursor']['member_byte_offset'] == asset['member_uncompressed_bytes'], 'scan_ledger_count_or_eof_mismatch')
    archive = stored_path(asset['archive_path']).resolve()
    _require(archive == (BULK_ROOT / (SNAPSHOT_ID + '.zip')).resolve(), 'reviewed_archive_path_mismatch')
    audit_path = stored_path(scan['cursor']['audit_path']).resolve()
    _require(audit_path == (archive.parent / 'scan-audit' / (SNAPSHOT_ID + '.sqlite3')).resolve(), 'source_inventory_path_mismatch')
    for document in (report, original):
        _require(document['snapshot_asset_id'] == asset['id'] and document['scan_task_id'] == scan['id']
                 and document['scan_state_unchanged'] == scan['state']
                 and document['archive_sha256'] == asset['archive_sha256'] and document['member_name'] == asset['member_name']
                 and document['member_crc32'] == asset['member_crc32']
                 and stored_path(document['archive_path']).resolve() == archive
                 and stored_path(document['source_id_inventory_path']).resolve() == audit_path, 'audit_source_receipt_mismatch')
        counts = {'observed_source_lines': SOURCE_LINES, 'source_unique_ids': SOURCE_UNIQUE,
                  'selected_source_unique_ids': SELECTED_UNIQUE, 'ledger_duplicate_lines': DUPLICATE_LINES,
                  'observed_duplicate_lines': DUPLICATE_LINES, 'colliding_source_ids': GROUPS}
        _require(all(type(document.get(key)) is int and document[key] == number for key, number in counts.items()), 'audit_source_counts_mismatch')
        _require(document['normalization_alias_collision_ids'] == [] and document['selected_target_collision_ids'] == []
                 and document['any_collision_record_matches_target'] is False, 'audit_target_or_alias_collision')
    _require(report['schema_version'] == 'source-collision-replay-2-header-validated'
             and report['original_replay_evidence_sha256'] == ORIGINAL_SHA256, 'unreviewed_audit_schema_or_parent')
    groups, prior_groups = report['collisions'], original['collisions']
    _require(isinstance(groups, list) and len(groups) == GROUPS and len(prior_groups) == GROUPS, 'collision_group_count_mismatch')
    originals = {group['normalized_arxiv_id']: group for group in prior_groups}
    identities, lines, offsets, ranges, dates = set(), set(), set(), [], []
    extra = observations = category_matches = different_titles = different_categories = 0
    for group in groups:
        identity = group['normalized_arxiv_id']
        _require(identity not in identities and identity in originals, 'collision_identity_set_mismatch')
        identities.add(identity)
        _require(group['selected_source_inventory'] is None, 'selected_inventory_collision_cannot_be_acknowledged')
        first, repeated = group['first_record'], group['duplicate_records']
        old = originals[identity]
        _require(isinstance(repeated, list) and repeated and len(repeated) == len(old['duplicate_records']), 'duplicate_occurrence_count_mismatch')
        _require(group['source_first_line'] == first['line_number'] == old['source_first_line'], 'first_occurrence_mismatch')
        records = [first] + repeated
        original_records = [old['first_record']] + old['duplicate_records']
        titles, categories_seen = set(), set()
        for record, old_record in zip(records, original_records):
            _require(all(record.get(key) == old_record.get(key) for key in NATIVE_FIELDS), 'native_source_proof_substitution')
            raw_id = record['raw_source_id']
            _require(isinstance(raw_id, str) and re.fullmatch(r'(?:[0-9]{4}\.[0-9]{4,5}|[A-Za-z][A-Za-z0-9.-]*/[0-9]{7})', raw_id)
                     and raw_id == first['raw_source_id'], 'native_ascii_identity_or_alias_mismatch')
            native = {'id': raw_id, 'title': record['title'], 'categories': ' '.join(record['categories']),
                      'versions': record['native_version_history']}
            parsed_id, title, categories, v1 = scanner._record_header(native)
            _require(parsed_id == identity == record['normalized_arxiv_id'] and v1 is not None, 'unknown_or_wrong_native_v1_identity')
            _require(v1 == record['v1_date_utc'] and v1[:10] < expected_scope['start_date'], 'native_v1_not_strictly_before_target')
            native_v1 = next(v for v in native['versions'] if isinstance(v, dict) and v.get('version') == 'v1' and scanner._date(v.get('created')))
            _require(native_v1.get('created') == record['native_v1_created'], 'native_v1_created_proof_mismatch')
            in_categories = bool(set(categories) & set(expected_scope['categories']))
            _require(record['selected_target_record'] is False and record['in_target_first_submission_window'] is False
                     and record.get('v1_date_unknown') is False and record['in_target_categories'] == in_categories, 'claimed_scope_flag_mismatch')
            number, offset, size = record['line_number'], record['member_byte_offset'], record['raw_record_bytes']
            _require(type(number) is int and 1 <= number <= SOURCE_LINES and number not in lines
                     and (number == first['line_number'] or number > first['line_number']), 'source_line_locator_invalid_or_reused')
            _require(type(offset) is int and offset >= 0 and offset not in offsets and type(size) is int and size > 0
                     and offset + size <= asset['member_uncompressed_bytes'], 'source_byte_locator_invalid_or_reused')
            _require(isinstance(record['raw_record_sha256'], str) and re.fullmatch('[a-f0-9]{64}', record['raw_record_sha256']), 'source_record_digest_invalid')
            _require(record['source_url'] == asset['source_manifest']['source_url'] and record['snapshot_asset_id'] == asset['id']
                     and record['archive_sha256'] == asset['archive_sha256'] and record['member'] == asset['member_name'], 'record_source_receipt_mismatch')
            lines.add(number); offsets.add(offset); ranges.append((number, offset, size)); dates.append(v1)
            observations += 1; category_matches += int(in_categories)
            titles.add(re.sub(r'\s+', ' ', title).strip()); categories_seen.add(tuple(sorted(categories)))
        byte_identical = all(record['raw_record_sha256'] == first['raw_record_sha256'] for record in repeated)
        _require(group['all_raw_source_ids_identical'] is True and group['all_source_record_bytes_identical'] == byte_identical, 'source_anomaly_claim_mismatch')
        different_titles += int(len(titles) > 1); different_categories += int(len(categories_seen) > 1); extra += len(repeated)
    _require(identities == set(originals) and extra == DUPLICATE_LINES and observations == GROUPS + DUPLICATE_LINES
             and SOURCE_LINES - SOURCE_UNIQUE == extra, 'source_duplicate_identity_or_arithmetic_mismatch')
    ordered = sorted(ranges)
    _require(all(right[1] >= left[1] + left[2] for left, right in zip(ordered, ordered[1:])), 'source_byte_ranges_overlap_or_order_mismatch')
    _require(report['all_duplicate_record_bytes_identical'] is False and different_titles == 1 and different_categories == 63,
             'real_global_source_anomalies_must_remain_visible')
    declared = report['record_header_revalidation']
    _require(declared['source_observations_checked'] == observations and declared['unknown_v1_dates'] == 0
             and declared['selected_target_observations'] == 0 and declared['target_category_observations'] == category_matches
             and declared['earliest_v1_date_utc'] == min(dates) and declared['latest_v1_date_utc'] == max(dates)
             and declared['global_source_anomalies_remain'] is True and declared['scope_exception_granted'] is False, 'header_revalidation_summary_mismatch')
    return {'acknowledged_duplicate_lines': extra, 'collision_groups': len(groups), 'source_observations_checked': observations,
            'earliest_v1_date_utc': min(dates), 'latest_v1_date_utc': max(dates), 'target_scope': expected_scope,
            'source_lines': SOURCE_LINES, 'source_unique_ids': SOURCE_UNIQUE, 'selected_source_unique_ids': SELECTED_UNIQUE,
            'groups_with_changed_titles': different_titles, 'groups_with_changed_categories': different_categories}


def review(asset, scan, scope, reference):
    result = {'configured': bool(reference), 'accepted': False, 'acknowledged_duplicate_lines': 0,
              'residual_duplicate_lines': scan.get('duplicate_records', 0) if isinstance(scan, dict) else None,
              'global_source_anomalies_remain': True, 'global_source_integrity_passed': False,
              'boundary': 'Only the pinned pre-2007 duplicate occurrences are acknowledged outside this target window. Independent census and stratified checks remain required.'}
    try:
        _require(isinstance(reference, dict) and reference.get('sha256') == HEADER_SHA256, 'explicit_pinned_review_reference_required')
        path, report = _pinned(reference['path'], HEADER_SHA256)
        _require(report.get('original_replay_evidence_sha256') == ORIGINAL_SHA256, 'original_replay_digest_not_pinned')
        original_path, original = _pinned(report['original_replay_evidence_path'], ORIGINAL_SHA256)
        details = _validate_report(asset, scan, scope, report, original)
        result.update(details, accepted=True, residual_duplicate_lines=0,
                      evidence_path=str(path), evidence_sha256=HEADER_SHA256,
                      original_replay_path=str(original_path), original_replay_sha256=ORIGINAL_SHA256,
                      snapshot_id=asset['id'], scan_task_id=scan['id'], global_scan_state=scan['state'])
    except (ValueError, KeyError, TypeError, OSError, StopIteration) as error:
        result['error'] = str(error)
    return result
