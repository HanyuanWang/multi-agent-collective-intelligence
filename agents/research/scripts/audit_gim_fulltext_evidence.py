"""Read-only, source-pinned audit of cached GIM research evidence.

This writes new immutable review artifacts only. It never acquires new sources,
updates the research database, runs the paper's code, or promotes analysis flags.
"""
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from bs4 import BeautifulSoup
from rt_agent import acquisition, store

PROOF = ROOT / 'data/acceptance/cached-organization-fulltext-20261103T104837912581Z.json'
METRICS = ['IC', 'RankIC', 'ICIR', 'RankICIR', 'AER', 'IR']


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def source(paper):
    path = Path(paper['raw_path']).resolve()
    if not path.is_relative_to((ROOT / 'data/raw').resolve()):
        raise ValueError('Raw asset is outside this research service')
    raw = path.read_bytes()
    if digest(raw) != paper['raw_sha256'] or path.name != paper['raw_sha256']:
        raise ValueError('Original raw SHA256 mismatch')
    soup = BeautifulSoup(raw, 'html.parser')
    identifier = paper['candidate_key'].split(':', 1)[1]
    banner = 'arXiv:' + identifier + paper['version']
    if banner not in soup.get_text(' ', strip=True):
        raise ValueError('Paper version banner missing from actual cached source')
    return {'paper': paper, 'soup': soup, 'raw_bytes': len(raw),
            'parsed': acquisition.parse_html(raw, paper['cached_content_url'], paper=True)}


def reference(src, element_id, quote=None):
    node = src['soup'].find(id=element_id)
    if node is None:
        raise ValueError('Missing exact source element ' + element_id)
    text = node.get_text(' ', strip=True)
    proof = {'source_url': src['paper']['cached_content_url'],
             'source_version': src['paper']['version'], 'raw_sha256': src['paper']['raw_sha256'],
             'original_native_checked_at': src['paper']['original_source_checked_at'],
             'locator': {'type': 'html_id', 'element_id': element_id,
                         'url': src['paper']['cached_content_url'] + '#' + element_id},
             'normalized_element_text_sha256': digest(text.encode('utf-8'))}
    if quote is not None:
        start = text.find(quote)
        if start < 0:
            raise ValueError('Evidence quote absent from source: ' + quote)
        proof.update(quote=quote, normalized_element_char_start=start,
                     normalized_element_char_end=start + len(quote))
    return proof


def table(src, element_id):
    node = src['soup'].find(id=element_id)
    raw_table = node.find('table')
    matrix = acquisition._table_rows(raw_table)
    stored_table_id = raw_table.get('id') or raw_table.parent.get('id')
    parsed = [section for section in src['parsed']['sections']
              if section.get('locator', {}).get('table_id') == stored_table_id]
    if len(parsed) != 1 or parsed[0]['locator']['rows'] != matrix:
        raise ValueError('Independent raw table and acquired L2 parser disagree: ' + element_id)
    return {'evidence': reference(src, element_id), 'parser_table_id': stored_table_id, 'rows': matrix,
            'row_and_column_indices': 'zero_based; repeated merged cells are expanded',
            'raw_vs_acquisition_table_rows_match': True}


def database_snapshot(sources):
    observations = []
    with store.connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        for src in sources:
            paper = src['paper']
            row = conn.execute('SELECT artifact_id,version,document,extraction FROM artifact_versions WHERE id=%s',
                               (paper['artifact_version_id'],)).fetchone()
            if not row:
                raise ValueError('Expected immutable L2 version is not in the database')
            document = row['document']
            if document.get('raw_sha256') != paper['raw_sha256'] or document.get('version') != paper['version']:
                raise ValueError('Persisted artifact source hash or version differs from audited raw asset')
            if document['sections'] != src['parsed']['sections']:
                raise ValueError('Persisted parsed blocks differ from independently parsed raw source')
            counts = conn.execute('SELECT count(*) AS n FROM experiment_results WHERE version_id=%s',
                                  (paper['artifact_version_id'],)).fetchone()
            observations.append({'candidate_key': paper['candidate_key'], 'artifact_id': row['artifact_id'],
                'artifact_version_id': paper['artifact_version_id'], 'source_version': paper['version'],
                'raw_sha256': paper['raw_sha256'], 'persisted_document_matches_independent_raw_parse': True,
                'stored_analysis_status': row['extraction'].get('analysis_status'),
                'stored_deep_analysis_complete': row['extraction'].get('coverage', {}).get('deep_analysis_complete', False),
                'standardized_experiment_rows': counts['n']})
    return observations


def audit():
    proof_raw = PROOF.read_bytes()
    originals = json.loads(proof_raw)
    sources = [source(paper) for paper in originals['papers']]
    cog = next(src for src in sources if src['paper']['candidate_key'] == 'arxiv:2511.18850')
    xalpha = next(src for src in sources if src['paper']['candidate_key'] == 'arxiv:2607.08332')
    hase = next(src for src in sources if src['paper']['candidate_key'] == 'arxiv:2607.03935')
    main = table(cog, 'S4.T1')
    records = []
    for row_index, row in enumerate(main['rows'][2:], 2):
        if len(row) != 10:
            raise ValueError('Main table does not have the expected 10 expanded columns')
        records.append({'category': row[0], 'method': row[1], 'dataset': row[2], 'horizon': row[3],
            'metrics': {metric: {'value_as_reported': row[column], 'row_index': row_index,
                'column_index': column, 'result_origin': 'authors_reported'}
                for column, metric in enumerate(METRICS, 4)},
            'table_id': 'S4.T1', 'source_version': 'v4', 'raw_sha256': cog['paper']['raw_sha256']})
    baseline = [row for row in records if row['category'] != 'CogAlpha']
    ours = next(row for row in records if row['category'] == 'CogAlpha')
    if len(baseline) != 21:
        raise ValueError('Main table baseline count is not 21')
    comparisons = []
    for metric in METRICS:
        best = max(baseline, key=lambda row: Decimal(row['metrics'][metric]['value_as_reported']))
        a = Decimal(ours['metrics'][metric]['value_as_reported'])
        b = Decimal(best['metrics'][metric]['value_as_reported'])
        comparisons.append({'metric': metric, 'CogAlpha': str(a), 'best_baseline_method': best['method'],
            'best_baseline': str(b), 'difference': str(a - b), 'CogAlpha_larger': a > b,
            'interpretation': 'deterministic comparison of printed values; no statistical significance inferred',
            'evidence': main['evidence']})
    method_specs = [
        ('input_and_hierarchy', 'Only daily OHLCV inputs; 21 specialized agents arranged in seven conceptual levels.', 'S3.SS1'),
        ('guidance', 'Five paraphrasing modes broaden factor-search prompts: light, moderate, creative, divergent, concrete.', 'S3.SS2'),
        ('quality_control', 'Four agent roles audit/repair code and semantics; the authors additionally report restricted execution, numerical screening, and future-information tests. These controls were not executed in this audit.', 'A1.SS3'),
        ('fitness_selection', 'Five metrics (IC, RankIC, ICIR, RankICIR, MI); qualified/elite candidates exceed every metric at the generation 65th/80th percentiles plus metric floors; retain two elite parents.', 'S3.SS4'),
        ('adaptive_generation', 'Prompts include two sampled valid and two worst-performing invalid candidates with fitness feedback and analysis.', 'S3.SS5'),
        ('evolution', 'Natural-language-guided code mutation, crossover, and crossover followed by mutation; each resulting factor is checked again.', 'S3.SS6'),
        ('training', 'Initial/parent/child pools 80/32/96, 24 generations, three eight-generation subcycles, fresh injection every two generations, >30% NaN rejection. Rolling step 126. LightGBM and Ridge combinations.', 'A2.SS4'),
        ('model', 'Default gpt-oss-120b; generator/evolution temperature sampled from 0.7 to 1.2, checker temperature 0.8, max tokens4096; default downstream LightGBM.', 'S4.SS1.SSS0.Px2.p1.1')]
    methods = [{'id': key, 'description': claim, 'claim_type': 'authors_reported_method',
                'evidence': reference(cog, node)} for key, claim, node in method_specs]
    splits = [
        ('CSI300', '2011-01-01', '2019-12-31', '2020-01-01', '2020-12-31', '2021-01-01', '2024-12-01', 'Qlib', 'A2.SS1.p1.1'),
        ('CSI500', '2011-01-01', '2019-12-31', '2020-01-01', '2020-12-31', '2021-01-01', '2024-12-01', 'Qlib', 'A2.SS1.p2.1'),
        ('S&P500', '2007-01-01', '2014-12-31', '2015-01-01', '2015-12-31', '2016-01-01', '2020-12-01', 'Qlib', 'A2.SS1.p3.1'),
        ('HSI', '2011-01-01', '2019-12-31', '2020-01-01', '2020-12-31', '2021-01-01', '2025-12-01', 'Yahoo Finance', 'A2.SS1.p4.1'),
        ('HSCI', '2011-01-01', '2019-12-31', '2020-01-01', '2020-12-31', '2021-01-01', '2025-12-01', 'Yahoo Finance', 'A2.SS1.p5.1')]
    datasets = [{'name_as_reported': name, 'train': [a, b], 'validation': [c, d], 'test': [e, f],
                 'provider_as_reported': provider, 'unit': 'stocks / daily observations',
                 'point_in_time_universe_and_adjustment_policy': None,
                 'evidence': reference(cog, node), 'provider_evidence': reference(cog, 'A2.SS1.p6.1')}
                for name, a, b, c, d, e, f, provider, node in splits]
    ablation = table(cog, 'A2.T3')
    generalization = table(cog, 'A2.T5')
    hyperparameters = table(cog, 'A2.T4')
    gap_specs = [
        ('uncertainty', 'No multi-run distribution, confidence intervals or hypothesis-test p-values are established for CogAlpha main results; Appendix B.6 explicitly describes one mining round.', 'A2.SS6', 'author_disclosed'),
        ('ablation_not_monotonic', 'Adding evolution alone lowers IC .0300→.0219 and ICIR .2501→.1932 while improving other columns; the cumulative ablation is not a factorial causal identification design.', 'A2.T3', 'source_supported_counterexample'),
        ('holdout_integrity', 'Chronological splits and code-level leakage-screen claims are present. The precise periods used for every evolutionary fitness and factor-selection decision, rolling-window lengths, purge/embargo at 10/30-day boundaries, and rerun logs are not established by the inspected CogAlpha protocol.', 'A2.SS4', 'not_established_in_inspected_source'),
        ('universe', 'Dataset names/providers and nominal constituent counts are described, but point-in-time membership, delisted-stock treatment, adjustment details, immutable data snapshot hashes, and benchmark instrument identifiers are not established.', 'A2.SS1', 'not_established_in_inspected_source'),
        ('baseline_fairness', '21 printed baseline rows and a 20-generated-factor combination policy are present. Complete seed, search-budget, hyperparameter, implementation-commit and repeated-run parity evidence is not established for every baseline.', 'S4.SS2', 'partially_described'),
        ('generalization_grid', 'Table5 contains six dataset–horizon groups, not the full five-dataset × two-horizon × two-training-method Cartesian grid. Only CSI300 reports both horizons and both Ridge/LightGBM CogAlpha combinations.', 'A2.T5', 'source_supported_scope_limit'),
        ('figures', 'Numeric plot values, figure rendering and supplementary assets were not independently validated; this audit checks text and HTML table cells.', 'S4.SS7', 'audit_scope_limit'),
        ('code_and_reproduction', 'Public prompt repository evidence was previously verified separately. A prompt-template release does not provide the full mining runtime, exact data snapshots or experiment outputs. This audit executes no research code.', 'A3.SS1', 'not_reproduced'),
        ('simulation', 'Reported portfolio measures are cost-aware Qlib simulations; the authors explicitly acknowledge that simulated execution does not establish live-market behavior.', 'Sx1', 'author_disclosed')]
    gaps = [{'id': key, 'detail': text, 'status': status, 'evidence': reference(cog, node)}
            for key, text, node, status in gap_specs]
    fallacy_specs = [
        ('Simpson paradox', 'unknown', 'Daily, subgroup and raw per-asset outcomes are unavailable; no subgroup reversal can be verified.'),
        ('Ecological fallacy', 'not_identified', 'Recorded claims concern aggregate held-out predictive metrics, not individual-level human causal effects.'),
        ('Berkson paradox', 'unknown', 'Factor acceptance is explicitly selected on fitness; induced conditional correlations cannot be audited without all rejected/accepted factor observations.'),
        ('Collider bias', 'unknown', 'No complete causal model, conditioning trace or per-factor data is provided for assessing collider-induced associations.'),
        ('Base-rate neglect', 'not_applicable_to_recorded_metrics', 'IC, RankIC and simulated return ratios are not diagnostic sensitivity/specificity claims.'),
        ('Regression to the mean', 'caution', 'Adaptive elite-factor selection and a single mining round do not establish stability across independent runs.'),
        ('Survivorship bias', 'unknown', 'Historical membership and delisted-stock treatment are not established by the dataset description.'),
        ('Look-elsewhere effect', 'caution', 'Many adaptive factors/configurations are explored; no multiplicity-adjusted inferential claim or repeated-search distribution is established.'),
        ('Garden of forking paths', 'caution', 'Search thresholds, guidance and pool settings create many research choices; sensitivity checks exist, but a preregistered fixed selection trace is unavailable.'),
        ('Correlation versus causation', 'caution', 'Predictive correlation and cumulative component ablation do not establish economic causation or isolated causal effects of each component.'),
        ('Reverse causality', 'unknown', 'Future-return prediction is the reported temporal target; actual code and time alignment were not executed to independently exclude leakage.')]
    cross_paper = [
        {'paper': 'arxiv:2607.03935', 'source_version': 'v1', 'scope': 'alpha-mining subsection and Table3 only',
         'finding': 'HASE baseline rows are explicitly referenced from CogAlpha. HASE Qwen3-8B reports .0308 IC, .0302 RankIC, .3414 ICIR, .3173 RankICIR, .1435 AER and1.7000 IR. This is author-reported HASE output against reused literature baselines, not this platform independently rerunning CogAlpha.',
         'evidence': reference(hase, 'S4.SS2.SSS2'), 'table': table(hase, 'S4.T3'),
         'platform_reproduction': False, 'deep_analysis_complete': False},
        {'paper': 'arxiv:2607.08332', 'source_version': 'v3', 'scope': 'comparison protocol only; not a full independent X-Alpha audit',
         'finding': 'X-Alpha describes a different shared rolling protocol: 1500 valid generated factors, five disjoint 40-factor groups, absolute correlation<.60, Ridge combinations, seven-metric averages. Its CogAlpha comparison RankIC .0373 must not be substituted for CogAlpha v4 Table1 .0814 from the earlier protocol.',
         'evidence': reference(xalpha, 'S4.SS2'), 'platform_reproduction': False, 'deep_analysis_complete': False}]
    return {'material_passport': {'origin_skill': 'academic-research-suite', 'workflow': 'experiment-agent',
        'mode': 'validate', 'verification_status': 'ANALYZED', 'version_label': 'gim_source_audit_v1',
        'origin_date': store.timestamp()},
        'result': 'SOURCE_EVIDENCE_AUDITED_WITH_GAPS', 'overall_confidence': 'CAUTION',
        'scope': 'CogAlpha v4 methods, all main/ablation/hyperparameter/generalization numeric tables; limited protocol cross-checks for X-Alpha v3 and HASE v1',
        'input_manifest': {'path': str(PROOF), 'sha256': digest(proof_raw)},
        'sources': [{key: src['paper'][key] for key in ('candidate_key', 'version', 'cached_content_url', 'raw_path',
             'raw_sha256', 'original_source_checked_at', 'artifact_id', 'artifact_version_id')} for src in sources],
        'source_time_basis': 'Preserved original native acquisition checks; local review time is not a new source fetch',
        'database_snapshot': database_snapshot(sources), 'methods': methods, 'datasets': datasets,
        'main_experiment': {'result_origin': 'authors_reported', 'dataset': 'CSI300', 'target_horizon_days': 10,
            'train': ['2011-01-01', '2019-12-31'], 'validation': ['2020-01-01', '2020-12-31'],
            'test': ['2021-01-01', '2024-12-01'], 'table': main, 'records': records,
            'baseline_count': len(baseline), 'printed_value_comparisons': comparisons,
            'CogAlpha_larger_than_best_baseline_metric_count': sum(c['CogAlpha_larger'] for c in comparisons),
            'statistical_significance': None, 'independent_platform_reproduction': False},
        'portfolio_conditions': {'top_k': 50, 'daily_max_replacements': 5, 'trade_price': 'open',
            'open_cost_decimal': '0.0005', 'close_cost_decimal': '0.0015', 'min_transaction_fee_CNY': '5',
            'framework': 'Qlib', 'evidence': reference(cog, 'A2.SS2'),
            'benchmark_instrument_id': None, 'initial_capital': None, 'slippage_model': None},
        'metric_definitions': {'IC': 'Mean daily cross-sectional Pearson correlation of factor/predicted return with subsequent return.',
            'RankIC': 'Mean daily cross-sectional rank correlation (Spearman-style).',
            'ICIR': 'Mean IC divided by temporal standard deviation of IC; not portfolio IR.',
            'RankICIR': 'Mean RankIC divided by its temporal standard deviation.',
            'MI': 'Mutual information used in search fitness; not a reported Table1 result column.',
            'AER': 'Arithmetic annualization of mean daily portfolio-minus-benchmark-minus-cost excess return; .1639 corresponds to16.39%, not a CAGR estimate.',
            'IR': 'Mean net daily excess return divided by its standard deviation, annualized by sqrt(N).',
            'evidence': reference(cog, 'A2.SS3')},
        'ablation': ablation, 'hyperparameters': hyperparameters, 'generalization': generalization,
        'compute': {'default_model': 'gpt-oss-120b', 'main_experiment_H100_count_as_reported': 1,
            'generation_time_as_reported': 'approximately1hour', 'single_factor_time_as_reported': '5–9seconds',
            'API_cost_claim_basis': 'Author reports a local model; this is not independently metered.',
            'evidence': reference(cog, 'A2.SS5')},
        'uncertainty': {'mining_rounds_as_reported': 1, 'confidence_interval': None, 'p_values': None,
            'between_run_standard_deviation': None, 'evidence': reference(cog, 'A2.SS6', 'single round')},
        'gaps': gaps, 'cross_paper_protocol_checks': cross_paper,
        'fallacy_scan': {'checked': 11, 'total': 11, 'absence_of_evidence_is_not_absence_of_bias': True,
            'items': [{'type': name, 'status': status, 'assessment': text} for name, status, text in fallacy_specs]},
        'reproducibility': {'method': 'not run', 'verdict': 'CANNOT_VERIFY', 'research_code_executions': 0},
        'integrity': {'production_database_mutations': 0, 'network_requests': 0, 'external_model_calls': 0,
            'deep_analysis_complete': False, 'all_GIM_papers_coverage_verified': False,
            'global_AI_coverage_verified': False, 'tables_visually_verified': False,
            'original_versions_and_evidence_retained': True}}


if __name__ == '__main__':
    review = audit()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    target = ROOT / 'data/acceptance' / ('gim-independent-fulltext-review-' + stamp + '.json')
    with target.open('x', encoding='utf-8') as output:
        json.dump(review, output, indent=2, ensure_ascii=False, default=str)
    report = target.with_suffix('.md')
    text = '''## Material Passport

- Origin Skill: academic-research-suite / experiment-agent
- Origin Mode: validate
- Verification Status: ANALYZED
- Version Label: gim_source_audit_v1

## Validation Report

CogAlpha 的原始 HTML v4、SHA256 及已入库 L2 版本逐一匹配。核对范围是方法、数据切分、四张数值表与实验条件；不代表完成整篇技术评审或独立复现。

CSI300、10 日预测、测试期 2021-01-01 至 2024-12-01：作者报告 IC 0.0591、RankIC 0.0814、ICIR 0.3410、RankICIR 0.4350、AER 0.1639、IR 1.8999（表1，#S4.T1）。六项中五项高于所列基线；RandomForest 的 RankICIR 0.4385 更高。AER 是扣成本后的算术年化超额收益；IR 不能与 ICIR 混用。

方法证据支持：仅 OHLCV 输入、21 个专业代理组成七层架构、五类提示改写、多代理代码检查与作者声称的泄漏检查、按五项指标筛选、代码变异与交叉。默认本地 gpt-oss-120b，80/32/96 个初始/父/子池、24 代；LightGBM/Ridge 组合与126步滚动训练。模拟使用 top50/drop5、开盘成交、买入0.05%/卖出0.15%、每笔最低5元费用。

### Warnings

- 附录B.6说明只有单轮因子挖掘；没有建立跨次运行标准差、置信区间或显著性。因此不能把表中差值写成统计显著提升。
- 累加消融并非所有指标单调上升：仅加入 Evolution 时 IC 从0.0300降至0.0219、ICIR从0.2501降至0.1932。不能说每一组件均改善所有指标。
- 表5只展示六组数据集—周期配置；CSI300展示双周期与两种组合模型，其他市场未覆盖完整笛卡尔组合。
- 未建立逐时点成分股/退市样本处理、不可变数据快照、所有搜索与选择环节的严格留出边界、滚动窗口长度、标签重叠隔离、全部基线配置与统一计算预算。静态泄漏检查的作者陈述不能替代复现验证。
- HASE v1表3明确引用CogAlpha的基线值；这些值不是本平台复跑。X-Alpha v3使用1500候选、五组40因子和Ridge等新协议，不能将其中CogAlpha RankIC0.0373与旧表0.0814直接混用。
- 当前数据库中三篇论文仍为 extractive_partial，标准化 experiment_results 为0；本审计只新增独立证据文件，没有修改生产数据库或深度分析标志。图表视觉核对、完整运行代码及复现仍有缺口。

### Fallacy Scan

11/11类已检查。原始逐股/逐日/完整候选数据不可用的偏差标记unknown；对多重搜索、择优和单轮随机性保留caution，不将未发现误写为排除偏差。

### Reproducibility

- Method: not run
- Verdict: CANNOT_VERIFY
- Network / external model / research-code calls: 0
- Organization-wide and two-year global coverage: not established by this known sample.
'''
    with report.open('x', encoding='utf-8') as output:
        output.write(text + '\nEvidence JSON: ' + target.name + '\n')
    print(json.dumps({'review': str(target), 'gap_report': str(report), 'result': review['result'],
        'database_artifacts_verified': len(review['database_snapshot']),
        'main_baselines': review['main_experiment']['baseline_count'],
        'main_metric_comparisons': len(review['main_experiment']['printed_value_comparisons']),
        'CogAlpha_larger_metrics': review['main_experiment']['CogAlpha_larger_than_best_baseline_metric_count'],
        'fallacy_checks': 11, 'production_database_mutations': 0}, ensure_ascii=False))
