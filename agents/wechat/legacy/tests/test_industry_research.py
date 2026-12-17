"""Evidence and non-discard policy for AI industry research rules."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wi_industry_research import analyze_research, ARTICLE_TYPES, DOMAINS


def doc(*paragraphs, title='AI行业技术研究', **extra):
    return {'title': title, 'url': 'https://research.example.org/article/2026/123',
        'analysis_allowed': True, 'integrity_status': 'FULL_VERIFIED',
        'paragraphs': [{'id': 'p' + str(i), 'text': p} for i, p in enumerate(paragraphs, 1)], **extra}


class IndustryEvidenceTests(unittest.TestCase):
    def test_ordinary_agent_rsi_model_cooling_are_not_ai_anchors(self):
        for title, text in [
            ('Travel agent market report', 'Travel agents compare holiday prices and business models.'),
            ('RSI股票技术指标分析', 'RSI相对强弱指数达到70%，市场模型预测股价上涨。'),
            ('市场模型分析', 'The market model compares sales growth of 30% and investment risk.'),
            ('冰箱液冷技术对比', '冰箱液冷技术降低成本30%，制冷行业竞争格局发生变化。'),
        ]:
            with self.subTest(title=title):
                r = analyze_research(doc(text, title=title))
                self.assertFalse(r['ai_context_found'])
                self.assertFalse(r['article_types'])
                self.assertFalse(r['observations'])

    def test_financing_only_is_not_technology_or_industry_research(self):
        r = analyze_research(doc('AI公司完成2亿元融资，投后估值20亿元。', title='AI公司完成融资'))
        self.assertEqual([x['code'] for x in r['article_types']], ['company_financing'])
        self.assertFalse(r['tracks']['industry']['related'])
        self.assertTrue(r['tracks']['startup']['related'])

    def test_robot_movie_is_not_research(self):
        r = analyze_research(doc('电影讲述机器人Agent的冒险，市场收入达到30亿元。', title='机器人电影影评'))
        self.assertFalse(r['ai_context_found'])
        self.assertFalse(r['observations'])

    def test_technical_agent_harness_and_rsi_model_anchors_are_preserved(self):
        for title, text in [
            ('Agent Harness技术路线研究', 'Agent Harness采用工具调用与验证器，实现任务评测。'),
            ('RSI模型自进化研究', '模型自进化技术路线采用参数更新与数据自生成。'),
        ]:
            with self.subTest(title=title):
                r = analyze_research(doc(text, title=title))
                self.assertTrue(r['tracks']['industry']['related'])

    def test_markdown_and_paragraph_objects_produce_compatible_evidence(self):
        text = 'AI Agent采用工具调用实现规划，技术瓶颈是验证器的误差。'
        a = analyze_research(doc(text))
        b = analyze_research(doc(markdown=text))
        self.assertEqual({x['code'] for x in a['article_types']}, {x['code'] for x in b['article_types']})
        self.assertEqual({(x['field'], x['quote']) for x in a['observations']}, {(x['field'], x['quote']) for x in b['observations']})
        self.assertTrue(all(x['paragraph_id'].startswith('markdown-') for x in b['observations']))

    def test_model_datatypes_versions_and_using_are_not_quantities(self):
        r = analyze_research(doc('Dequantize INT4 weights to BF16 using NVIDIA CUDA cores. Model version1.0 uses CUDA12.4.', title='AI模型推理优化'))
        self.assertEqual(r['quantitative_observations'], [])
        self.assertFalse(r['reliable_quantitative_data'])

    def test_real_attached_units_and_currency_quantities_are_retained(self):
        r = analyze_research(doc('AI inference needs 128GB and 10ms, improves 60%, costs $5million and uses 70B parameters.'))
        self.assertEqual({q['raw_value'] for q in r['quantitative_observations']}, {'128GB', '10ms', '60%', '$5million', '70B parameters'})
        for q in r['quantitative_observations']:
            self.assertIn(q['raw_value'], q['quote'])
            self.assertEqual(q['verification_status'], 'UNVERIFIED')

    def test_english_units_do_not_match_word_prefixes(self):
        r = analyze_research(doc('AI BF16 using FP32, version1.0ms, value 128GBother, 10milliseconds, and 4MWhome do not report standalone measurements.'))
        self.assertEqual(r['quantitative_observations'], [])

    def test_metadata_summary_participates_in_industry_candidate_classification(self):
        r = analyze_research({'title':'研究材料', 'url':'https://example.org/article/123',
            'summary':'AI Agent技术路线比较：验证器与记忆机制', 'paragraphs':[], 'analysis_allowed':False}, metadata_only=True)
        self.assertTrue(r['tracks']['industry']['relevant'])
        self.assertEqual(r['tracks']['industry']['relevance'], 'CANDIDATE')
        self.assertIn('technology_comparison', [x['code'] for x in r['article_types']])
        self.assertTrue(any(e['paragraph_id']=='_snippet' for x in r['article_types'] for e in x['evidence']))

    def test_summary_quantities_never_become_body_facts(self):
        r = analyze_research({'title':'研究材料', 'summary':'预计2030年AI市场规模100亿元，推理成本降低60%。',
            'paragraphs':[], 'integrity_status':'TITLE_ONLY'}, metadata_only=True)
        self.assertTrue(r['article_types'])
        self.assertEqual(r['observations'], [])
        self.assertEqual(r['quantitative_observations'], [])
        self.assertEqual(r['data_years'], [])
        self.assertFalse(r['reliable_quantitative_data'])

    def test_company_free_technology_research_is_retained(self):
        d = doc('本文研究AI Agent的技术路线。采用记忆机制和工具调用实现任务分解。',
            '我们认为，验证器与奖励模型能够改善训练反馈，但长期任务的验证仍存在局限和技术瓶颈。')
        result = analyze_research(d)
        self.assertTrue(result['tracks']['industry']['related'])
        self.assertFalse(result['tracks']['startup']['related'])
        self.assertFalse(result['tracks']['industry']['company_or_funding_required'])
        self.assertFalse(result['companies'])
        self.assertIn('technology_comparison', [v['code'] for v in result['article_types']])
        self.assertTrue(result['fields']['limitations']['observations'])

    def test_chinese_robotics_research_without_literal_ai_is_retained(self):
        r = analyze_research(doc('机器人技术路线采用模仿学习与运动控制，数据壁垒仍是商业化瓶颈。', title='机器人技术路线深度研究'))
        self.assertTrue(r['tracks']['industry']['relevant'])
        self.assertIn('embodied_robotics', [v['code'] for v in r['domains']])

    def test_company_names_in_same_quote_keep_distinct_observation_ids(self):
        r = analyze_research(doc('AI部署案例包括Acme与Example。', company_names=['Acme', 'Example']))
        self.assertEqual(set(r['companies']), {'Acme', 'Example'})
        self.assertEqual(len({o['id'] for o in r['company_cases']}), 2)

    def test_english_ai_letters_inside_words_are_not_ai_evidence(self):
        r = analyze_research(doc('The company said market size reached 100 million. The train route improved.', title='A report'))
        self.assertFalse(r['ai_context_found'])
        self.assertFalse(r['observations'])

    def test_taxonomies_cover_nine_categories_eight_domains(self):
        self.assertEqual(len(ARTICLE_TYPES), 9)
        self.assertEqual(len(DOMAINS), 8)

    def test_every_observation_has_exact_original_paragraph_evidence(self):
        d = doc('AI推理优化采用量化实现部署，推理延迟降低30%，但精度下降是技术瓶颈。')
        result = analyze_research(d)
        by_id = {p['id']: p['text'] for p in d['paragraphs']}
        self.assertTrue(result['observations'])
        for o in result['observations']:
            self.assertIn(o['quote'], by_id[o['paragraph_id']])
            self.assertEqual(o['verification_status'], 'UNVERIFIED')
            self.assertFalse(o['independently_verified'])

    def test_metadata_cannot_create_body_facts_numbers_or_verified_conclusions(self):
        d = doc('论文显示AI市场规模100亿元，技术性能提升50%。',
            title='AI推理优化：技术路线与市场规模',
            snippet='预计2030年AI市场规模100亿元',
            links=[{'url': 'https://source.example.org/report'}])
        r = analyze_research(d, metadata_only=True)
        self.assertTrue(r['article_types'])
        self.assertTrue(all(v['provisional'] for v in r['article_types']))
        self.assertEqual(r['observations'], [])
        self.assertEqual(r['quantitative_observations'], [])
        self.assertEqual(r['citation_candidates'], [])
        self.assertFalse(r['reliable_quantitative_data'])
        self.assertTrue(all(v['state'] == 'NOT_ANALYZED_METADATA_ONLY' for v in r['fields'].values()))

    def test_false_analysis_permission_forces_metadata_scope(self):
        r = analyze_research(doc('AI市场规模达到100亿元。', analysis_allowed=False))
        self.assertTrue(r['metadata_only'])
        self.assertFalse(r['observations'])

    def test_valuation_is_separate_from_financing(self):
        r = analyze_research(doc('AI公司完成2亿元融资，投后估值20亿元。'))
        values = {o['raw_value']: o['metric_role'] for o in r['quantitative_observations']}
        self.assertEqual(values['2亿元'], 'FUNDING')
        self.assertEqual(values['20亿元'], 'VALUATION')
        self.assertFalse(r['companies'])

    def test_different_market_forecasts_are_kept_with_years_scope_and_status(self):
        d = doc('机构甲预计2030年全球AI市场规模达到100亿美元，包含基础设施。',
            '机构乙预测2030年中国AI软件市场规模达到80亿元，不包含硬件。')
        r = analyze_research(d)
        q = r['quantitative_observations']
        self.assertEqual(len(q), 2)
        self.assertEqual({x['raw_value'] for x in q}, {'100亿美元', '80亿元'})
        self.assertTrue(all(x['assertion_kind'] == 'FORECAST' and x['data_year'] == 2030 for x in q))
        self.assertIn('包含基础设施', q[0]['scope'][0])
        self.assertIn('不包含硬件', q[1]['scope'][0])
        self.assertFalse(r['reliable_quantitative_data'])

    def test_navigation_does_not_become_deep_research_due_to_ai_keywords(self):
        d = doc('AI GPU Agent 产品定价市场规模竞争格局研究报告。' * 20,
            title='关于我们', url='https://research.example.org/about')
        r = analyze_research(d)
        self.assertEqual(r['classification_status'], 'NAVIGATION_NOT_RESEARCH')
        self.assertFalse(r['article_types'])
        self.assertFalse(r['observations'])
        self.assertFalse(r['quality_assessment']['high_value_candidate'])

    def test_paper_or_benchmark_is_material_not_a_verified_wechat_article(self):
        r = analyze_research(doc('该论文提出AI Agent训练方法，SWE-bench benchmark结果提升12%。',
            title='AI Agent开源论文与Benchmark', source_kind='research_paper'))
        self.assertIn('papers_benchmarks', [v['code'] for v in r['article_types']])
        self.assertEqual(r['source']['source_kind'], 'research_paper')
        self.assertFalse(r['key_facts_verified'])
        self.assertNotIn('FULL_VERIFIED', r['verification_status'])

    def test_reference_link_never_proves_claim_support(self):
        r = analyze_research(doc('AI推理成本下降30%，参考论文 https://arxiv.org/abs/2601.12345 。',
            links=[{'url': 'https://arxiv.org/abs/2601.12345', 'text': '论文'}]))
        self.assertTrue(r['citation_candidates'])
        self.assertTrue(all(not c['supports_claim_verified'] for c in r['citation_candidates']))
        self.assertTrue(all(not c['independent_access_performed'] for c in r['citation_candidates']))
        self.assertEqual(r['verification_status'], 'NOT_INDEPENDENTLY_VERIFIED')

    def test_english_ordinary_words_do_not_become_companies(self):
        r = analyze_research(doc('Today we analyze AI inference architecture and compare training methods. '
            'The Coming Year is uncertain, and Open models may reduce costs by 10%.'))
        self.assertEqual(r['companies'], [])
        self.assertEqual(r['company_cases'], [])

    def test_explicit_company_case_does_not_create_verified_identity(self):
        r = analyze_research(doc('AI案例展示Acme Inc.采用推理优化实现部署。'))
        self.assertEqual(r['companies'], ['Acme Inc.'])
        self.assertTrue(all(v['entity_status'] == 'EXPLICIT_NAME_CANDIDATE_NOT_IDENTITY_VERIFIED' for v in r['company_cases']))

    def test_multiple_years_not_forced_into_one_statistical_year(self):
        r = analyze_research(doc('2025年AI市场规模100亿元，预计2030年达到300亿元。'))
        self.assertEqual(r['data_years'], [2025, 2030])
        self.assertTrue(all(o['data_year'] is None for o in r['quantitative_observations']))

    def test_topics_link_rsi_components_and_compute_components(self):
        r = analyze_research(doc('RSI模型自进化采用数据自生成、模型参数更新、验证器和Harness自改进。',
            'AI算力包含GPU、AI芯片、推理优化、Token成本、AI电源和AI数据中心。'))
        topics = {x['topic'] for x in r['topics']}
        self.assertTrue({'RSI模型自进化', '数据自生成与合成数据', '模型参数更新', '验证器与奖励模型', 'Harness自改进'} <= topics)
        self.assertTrue({'AI算力', 'GPU与AI芯片', '推理优化', '算力与Token成本', 'AI电源与数据中心'} <= topics)

    def test_missing_fields_are_not_claimed_absent(self):
        r = analyze_research(doc('AI Agent采用工具调用实现任务分解。'))
        self.assertEqual(r['fields']['market_size']['state'], 'NOT_EXTRACTED')
        self.assertEqual(r['fields']['market_size']['observations'], [])

    def test_deterministic_ids_preserve_distinct_scopes(self):
        d = doc('预计2030年AI软件市场规模100亿元。', '预计2030年AI硬件市场规模100亿元。')
        a, b = analyze_research(d), analyze_research(d)
        self.assertEqual([o['id'] for o in a['observations']], [o['id'] for o in b['observations']])
        self.assertEqual(len({o['id'] for o in a['quantitative_observations']}), 2)


if __name__ == '__main__':
    unittest.main()
