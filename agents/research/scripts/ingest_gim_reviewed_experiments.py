"""Version already-reviewed CogAlpha Table1 cells; dry-run unless --apply.

No source acquisition, model calls, research-code execution or schema changes.
The original document, timestamps, findings and relations remain intact.
"""
import argparse
import copy
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import sys
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from bs4 import BeautifulSoup
from psycopg.types.json import Jsonb
from rt_agent import acquisition, store

AUDIT = ROOT / 'data/acceptance/gim-independent-fulltext-review-20261103T115425209260Z.json'
AUDIT_SHA256 = 'dcbbc48cefa7df572eb19de8306e545be7dd05250c600c5e176a0a2700da3a63'
EXTRACTOR = 'reviewed-cogalpha-table1-1.0'
KEY = 'arxiv:2511.18850'
SOURCE_URL = 'https://arxiv.org/html/2511.18850v4'
METRICS = ['IC', 'RankIC', 'ICIR', 'RankICIR', 'AER', 'IR']


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def load_audit():
    raw = AUDIT.read_bytes()
    if sha(raw) != AUDIT_SHA256:
        raise ValueError('Immutable reviewed evidence file SHA256 differs')
    review = json.loads(raw)
    source = next(row for row in review['sources'] if row['candidate_key'] == KEY)
    path = Path(source['raw_path']).resolve()
    if not path.is_relative_to((ROOT / 'data/raw').resolve()) or path.name != source['raw_sha256']:
        raise ValueError('Reviewed raw asset is not the expected content-addressed local source')
    raw = path.read_bytes()
    if sha(raw) != source['raw_sha256']:
        raise ValueError('Original reviewed raw source SHA256 differs')
    return review, source, raw


def located_context(document, soup, element_id, raw_sha256):
    node = soup.find(id=element_id)
    if node is None:
        raise ValueError('Required separately-evidenced experimental condition is absent')
    quote = node.get_text(' ', strip=True)
    found = [(index, section, section.get('text', '').find(quote))
             for index, section in enumerate(document['sections']) if quote in section.get('text', '')]
    if not quote or len(found) != 1:
        raise ValueError('Condition quote does not have one exact existing-document match: ' + element_id)
    index, section, start = found[0]
    return {'source_url': SOURCE_URL, 'source_version': 'v4', 'raw_sha256': raw_sha256,
        'quote': quote, 'locator': {'type': 'html', 'element_id': element_id,
            'document_section_index': index, 'section': section['heading'],
            'char_start': start, 'char_end': start + len(quote)}}


def build_extraction(document, original, review, raw):
    source = next(row for row in review['sources'] if row['candidate_key'] == KEY)
    digest = sha(raw)
    if source['version'] != 'v4' or source['cached_content_url'] != SOURCE_URL or digest != source['raw_sha256']:
        raise ValueError('Reviewed raw source identity, version or SHA256 differs')
    if document.get('artifact_key') != KEY or document.get('version') != 'v4' or document.get('raw_sha256') != digest:
        raise ValueError('Current fulltext document is not the exact reviewed paper version and SHA256')
    soup = BeautifulSoup(raw, 'html.parser')
    if 'arXiv:2511.18850v4' not in soup.get_text(' ', strip=True):
        raise ValueError('Actual HTML does not contain the reviewed version banner')
    parsed = acquisition.parse_html(raw, SOURCE_URL, paper=True)
    if parsed['sections'] != document['sections']:
        raise ValueError('Existing document sections differ from the original full HTML parse')
    figure = soup.find(id='S4.T1')
    if figure is None or figure.find('table') is None:
        raise ValueError('Exact reviewed main table is unavailable')
    raw_table = figure.find('table')
    table_id = raw_table.get('id') or raw_table.parent.get('id')
    rows = acquisition._table_rows(raw_table)
    reviewed = review['main_experiment']
    if rows != reviewed['table']['rows'] or len(rows) != 24 or rows[1][4:] != METRICS:
        raise ValueError('Reviewed table matrix/header differs from actual raw source')
    sections = [(i, s) for i, s in enumerate(document['sections']) if s.get('locator', {}).get('table_id') == table_id]
    if len(sections) != 1 or sections[0][1]['locator'].get('rows') != rows:
        raise ValueError('Exact existing table locator/matrix cannot support the results')
    section_index, section = sections[0]
    conditions = {
        'dataset_horizon_periods': located_context(document, soup, 'S4.SS1.SSS0.Px1.p1.1', digest),
        'backtest_fees': located_context(document, soup, 'A2.SS2.p1.1', digest),
        'metric_definitions': located_context(document, soup, 'A2.SS3.p1.1', digest),
        'single_round_uncertainty': located_context(document, soup, 'A2.SS6.p1.1', digest)}
    result = copy.deepcopy(original)
    prior = result.get('experiments', [])
    if any(row.get('result_origin') == 'platform_reproduced' or row.get('reproduced') for row in prior):
        raise ValueError('Unexpected reproduction claim in original extraction; manual review required')
    experiments = []
    records = reviewed['records']
    if len(records) != 22:
        raise ValueError('Review must describe exactly22 methods')
    for row_index, (row, record) in enumerate(zip(rows[2:], records), 2):
        if len(row) != 10 or row[:4] != [record['category'], record['method'], record['dataset'], record['horizon']]:
            raise ValueError('Method/dataset/horizon row identity differs from reviewed source')
        if row[2] != 'CSI300' or row[3] != '10 days':
            raise ValueError('This reviewed protocol only supports actual CSI300 10-day rows')
        quote = ' | '.join(row)
        start = section['text'].find(quote)
        if start < 0 or section['text'].count(quote) != 1:
            raise ValueError('Context-bearing result row is not one exact existing-document quote')
        for column, metric in enumerate(METRICS, 4):
            cell = record['metrics'][metric]
            if cell['row_index'] != row_index or cell['column_index'] != column or cell['value_as_reported'] != row[column]:
                raise ValueError('Reviewed metric/cell value or coordinates differ from raw source')
            if not re.fullmatch(r'[+-]?\d+(?:\.\d+)?', row[column]):
                raise ValueError('Metric is not a finite scalar printed value')
            value = Decimal(row[column])
            identity = '2511.18850v4:S4.T1:r' + str(row_index) + ':c' + str(column)
            locator = dict(section['locator'], source_url=SOURCE_URL, source_version='v4',
                raw_sha256=digest, figure_id='S4.T1', document_section_index=section_index,
                row=row_index + 1, column=column + 1, index_basis='row/column1-based; index fields0-based',
                row_index=row_index, column_index=column, category=row[0], row_label=row[1],
                dataset_column=row[2], horizon_column=row[3], column_label=metric,
                cell_value_as_reported=row[column], header_rows=rows[:2],
                char_start=start, char_end=start + len(quote))
            experiments.append({'reviewed_cell_id': identity, 'artifact_version': 'v4',
                'task': 'alpha_factor_mining / subsequent-return prediction', 'method': row[1],
                'method_category': row[0], 'row_label': row[1], 'dataset': 'CSI300', 'dataset_version': None,
                'split': 'test', 'prediction_horizon_days': 10,
                'train_period': ['2011-01-01', '2019-12-31'],
                'validation_period': ['2020-01-01', '2020-12-31'],
                'test_period': ['2021-01-01', '2024-12-01'],
                'metric': metric, 'value': float(value), 'value_as_reported': row[column],
                'unit': 'annualized_excess_return_decimal' if metric == 'AER' else 'dimensionless',
                'direction': 'higher_is_better_within_printed_table',
                'baseline': None if row[0] == 'CogAlpha' else row[1],
                'hardware': None, 'compute_budget': None,
                'evaluation_setting': {'framework': 'Qlib', 'top_k': 50, 'daily_max_replacements': 5,
                    'trade_price': 'open', 'open_cost_decimal': '0.0005', 'close_cost_decimal': '0.0015',
                    'minimum_fee_CNY': '5', 'benchmark_instrument_id': None,
                    'condition_evidence': conditions},
                'uncertainty': {'mining_rounds_as_reported': 1 if row[0] == 'CogAlpha' else None,
                    'confidence_interval': None, 'p_value': None,
                    'between_run_standard_deviation': None, 'evaluation_seed_count': None,
                    'condition_scope': 'CogAlpha factor-mining round only' if row[0] == 'CogAlpha'
                    else 'Baseline method-specific run count not established by AppendixB.6'},
                'study_level_mining_context': {'author_reports_one_factor_mining_round': True,
                    'this_baseline_method_specific_run_count': None},
                'evidence_locator': locator, 'quote': quote, 'source_url': SOURCE_URL,
                'source_version': 'v4', 'raw_sha256': digest,
                'review_source': {'path': str(AUDIT), 'sha256': AUDIT_SHA256,
                    'verification_status': 'ANALYZED', 'extractor_version': EXTRACTOR},
                'result_origin': 'author_reported', 'reproduced': False,
                'verification_status': 'source_table_cell_and_context_verified',
                'comparison_status': 'within_paper_table1_conditions_only',
                'note': '原表数值与单元格及实验条件证据已逐项核对；不是统计显著性、平台复现或全文深度分析完成声明'})
    if len(experiments) != 132:
        raise ValueError('Exactly132 reviewed cells are required')
    old = {row.get('reviewed_cell_id'): row for row in prior if row.get('reviewed_cell_id')}
    fresh = {row['reviewed_cell_id']: row for row in experiments}
    if any(key in fresh and old[key] != fresh[key] for key in old):
        raise ValueError('A prior reviewed cell has conflicting content; new reviewer version required')
    result['experiments'] = copy.deepcopy(prior) + [row for row in experiments if row['reviewed_cell_id'] not in old]
    result['extractor_version'] = EXTRACTOR
    result['analysis_status'] = 'extractive_partial'
    result.setdefault('coverage', {}).update(deep_analysis_complete=False,
        reviewed_experiment_tables=[{'source_version': 'v4', 'figure_id': 'S4.T1', 'cells': 132,
            'status': 'source_table_cell_and_context_verified', 'independent_reproduction': False}])
    result['reviewed_experiment_provenance'] = {'audit_path': str(AUDIT), 'audit_sha256': AUDIT_SHA256,
        'source_url': SOURCE_URL, 'raw_sha256': digest, 'new_source_fetch': False}
    if result.get('findings', []) != original.get('findings', []) or result.get('relations', []) != original.get('relations', []):
        raise ValueError('Original findings/relations were altered')
    return result


def run(apply=False, base='http://127.0.0.1:18790'):
    review, proof, raw = load_audit()
    with store.connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        artifact = conn.execute('SELECT * FROM research_artifacts WHERE artifact_key=%s', (KEY,)).fetchone()
        version = conn.execute('SELECT * FROM artifact_versions WHERE id=%s', (artifact['current_version'],)).fetchone()
        previous_count = conn.execute('SELECT count(*) AS n FROM artifact_versions WHERE artifact_id=%s', (artifact['id'],)).fetchone()['n']
    document = version['document']
    extracted = build_extraction(document, version['extraction'], review, raw)
    cells = [row for row in extracted['experiments'] if row.get('reviewed_cell_id')]
    report = {'checked_at': store.timestamp(), 'apply': apply, 'candidate_key': KEY,
        'artifact_id': artifact['id'], 'previous_current_version': version['id'],
        'source_url': SOURCE_URL, 'source_version': 'v4', 'raw_sha256': proof['raw_sha256'],
        'audit_path': str(AUDIT), 'audit_sha256': AUDIT_SHA256, 'new_extractor_version': EXTRACTOR,
        'reviewed_cells': len(cells), 'new_cell_count': len(extracted['experiments']) - len(version['extraction'].get('experiments', [])),
        'original_findings': len(version['extraction'].get('findings', [])),
        'original_relations': len(version['extraction'].get('relations', [])),
        'original_document_and_fetched_at_unchanged': True, 'analysis_status': 'extractive_partial',
        'deep_analysis_complete': False, 'network_source_requests': 0, 'external_model_calls': 0,
        'research_code_executions': 0, 'production_database_mutations': 0,
        'result': 'DRY_RUN_VALIDATED', 'experiments': cells}
    if not apply:
        return report
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    backup = ROOT / 'data/acceptance' / ('gim-reviewed-experiments-before-' + stamp + '.json')
    with backup.open('x', encoding='utf-8') as output:
        json.dump({'captured_at': store.timestamp(), 'artifact': artifact, 'current_version': version},
                  output, ensure_ascii=False, indent=2, default=str)
    # Refuse a concurrent source/extraction change after review, before any write.
    if store.one('SELECT current_version FROM research_artifacts WHERE id=%s', (artifact['id'],))['current_version'] != version['id']:
        raise ValueError('Artifact changed during validation; no extraction was ingested')
    job_id = store.identifier()
    store.one('''INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role)
        VALUES(%s,'backfill','pipeline_managed','reviewed_experiment_cells',%s,%s,'pipeline_reference') RETURNING id''',
        (job_id, Jsonb({'provider': 'local_reviewed_table', 'candidate_key': KEY,
            'prior_artifact_version': version['id'], 'audit_sha256': AUDIT_SHA256}),
         Jsonb({'network_requests': 0, 'external_model_calls': 0, 'research_code_executions': 0})))
    try:
        saved = store.ingest(document, extracted, job_id)
        replay = store.ingest(document, extracted, job_id)
        with store.connection() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            current = conn.execute('SELECT current_version FROM research_artifacts WHERE id=%s', (artifact['id'],)).fetchone()
            persisted = conn.execute('SELECT * FROM artifact_versions WHERE id=%s', (saved['version_id'],)).fetchone()
            results = conn.execute('''SELECT r.data,e.quote,e.locator FROM experiment_results r
                JOIN evidence e ON e.id=r.evidence_id WHERE r.version_id=%s''', (saved['version_id'],)).fetchall()
            persisted_counts = conn.execute('''SELECT
                (SELECT count(*) FROM technical_findings WHERE version_id=%s) AS findings,
                (SELECT count(*) FROM entity_relations WHERE version_id=%s) AS relations''',
                (saved['version_id'], saved['version_id'])).fetchone()
            old = conn.execute('SELECT document,extraction FROM artifact_versions WHERE id=%s', (version['id'],)).fetchone()
            count = conn.execute('SELECT count(*) AS n FROM artifact_versions WHERE artifact_id=%s', (artifact['id'],)).fetchone()['n']
        persisted_cells = [row['data'] for row in results if row['data'].get('reviewed_cell_id')]
        expected_map = {row['reviewed_cell_id']: row for row in cells}
        actual_map = {row['reviewed_cell_id']: row for row in persisted_cells}
        if (len(persisted_cells) != 132 or current['current_version'] != saved['version_id'] or
            actual_map != expected_map or any(row['quote'] != row['data']['quote'] or
                row['locator'] != row['data']['evidence_locator'] for row in results) or
            persisted_counts['findings'] != len(extracted.get('findings', [])) or
            persisted_counts['relations'] != len(extracted.get('relations', [])) or
            persisted['extraction'].get('findings', []) != version['extraction'].get('findings', []) or
            persisted['extraction'].get('relations', []) != version['extraction'].get('relations', []) or
            persisted['document'] != document or old['document'] != document or old['extraction'] != version['extraction'] or
            persisted['extraction'].get('coverage', {}).get('deep_analysis_complete') or
            replay['version_id'] != saved['version_id'] or replay['changed']):
            raise ValueError('Post-ingest preservation, evidence, promotion or idempotence verification failed')
        with urlopen(base + '/api/artifacts/' + artifact['id'], timeout=20) as response:
            api = json.load(response)
        api_cells = [row['data'] for row in api.get('experiments', []) if row['data'].get('reviewed_cell_id')]
        if (len(api_cells) != 132 or {row['reviewed_cell_id']: row for row in api_cells} != expected_map or
            api.get('analysis_status') != 'extractive_partial' or any(row.get('reproduced') for row in api_cells)):
            raise ValueError('Existing API did not return132 author-reported partial-analysis cells')
        store.one("UPDATE research_jobs SET status='completed',stage='reviewed_table_source_verified_not_reproduced',last_success_at=now() WHERE id=%s RETURNING id", (job_id,))
        report.update(result='PASS_REVIEWED_EXPERIMENTS', production_database_mutations='new_extraction_version_and132_results_only',
            job_id=job_id, backup_path=str(backup), backup_sha256=sha(backup.read_bytes()),
            artifact_version_id=saved['version_id'], changed=saved['changed'],
            artifact_version_count_before=previous_count, artifact_version_count_after=count,
            original_version_retained=True, document_timestamp_unchanged=True,
            findings_and_relations_preserved=True, idempotent_replay_same_version=True,
            persisted_findings=persisted_counts['findings'], persisted_relations=persisted_counts['relations'],
            persisted_reviewed_cells=len(persisted_cells), api_reviewed_cells=len(api_cells),
            api_url=base + '/api/artifacts/' + artifact['id'])
        store.event(job_id, 'reviewed_experiment_cells', 'saved',
            'CogAlpha原表132个作者报告值经来源与条件核验入库；保留旧版，未标记深度分析或复现完成',
            {key: value for key, value in report.items() if key != 'experiments'})
        return report
    except Exception as exc:
        store.one("UPDATE research_jobs SET status='failed',stage='reviewed_experiment_cells_failed',error=%s WHERE id=%s RETURNING id",
                  (Jsonb({'code': type(exc).__name__, 'message': str(exc)}), job_id))
        raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('--apply', action='store_true')
    parser.add_argument('--base', default='http://127.0.0.1:18790'); args = parser.parse_args()
    report = run(args.apply, args.base)
    target = ROOT / 'data/acceptance' / ('gim-reviewed-experiments-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    with target.open('x', encoding='utf-8') as output:
        json.dump(report, output, ensure_ascii=False, indent=2, default=str)
    print(json.dumps({key: value for key, value in report.items() if key != 'experiments'} | {'record': str(target)}, ensure_ascii=False, default=str))
