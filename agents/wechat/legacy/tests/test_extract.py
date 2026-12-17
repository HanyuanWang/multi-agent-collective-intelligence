"""Synthetic fixtures verify bounds; they are never loaded as product records."""
import importlib.util
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import wi_extract as extractor


def article(*texts, **extra):
    return {'url': 'https://example.org/synthetic-test', 'publisher': '合成测试发布方',
            'title': '具身智能合成测试', 'published_at': '2026-11-01',
            'analysis_allowed': True, 'integrity_status': 'FULL_VERIFIED',
            'paragraphs': [{'id': f'p{i + 1}', 'text': text} for i, text in enumerate(texts)], **extra}


def facts(data, field):
    return [f for f in extractor.extract(data)['facts'] if f['field'] == field]


class ExtractionTests(unittest.TestCase):
    def test_gate_rejects_partial_and_permission_missing(self):
        for status in ('PARTIAL_CONTENT', 'TITLE_ONLY', 'ACCESS_RESTRICTED', 'PARSE_FAILED'):
            self.assertEqual(extractor.extract(article('合成科技完成近亿元A轮融资。', integrity_status=status))['facts'], [])
        self.assertEqual(extractor.extract(article('合成科技完成近亿元A轮融资。', analysis_allowed=False))['facts'], [])

    def test_financing_preserves_qualifier_round_and_investor_role(self):
        data = article('合成科技（Synthetic）完成近亿元人民币A轮融资，由 IDG 资本领投，启明创投、禾赛科技跟投。')
        result = extractor.extract(data)
        event = next(f for f in result['facts'] if f['field'] == 'funding_event')
        self.assertEqual(event['entity_name'], '合成科技')
        self.assertEqual(event['value']['amount_original'], '近亿元人民币')
        self.assertEqual(event['value']['round'], 'A轮')
        self.assertEqual(event['value']['currency'], 'CNY')
        self.assertIsNone(event['value']['post_money_valuation'])
        self.assertEqual(event['value']['investors'][0], {'reported_name': 'IDG 资本', 'standard_name': 'IDG资本', 'role': '领投'})
        self.assertNotIn('禾赛科技', [c['name'] for c in result['companies']])
        self.assertEqual(result['companies'][0]['aliases'], ['Synthetic'])

    def test_separate_rounds_and_cumulative_not_round(self):
        data = article('合成科技完成数千万元人民币种子轮融资。',
                       '合成科技完成数亿元人民币A轮融资，累计融资超过十亿元人民币。')
        events = facts(data, 'funding_event')
        self.assertEqual(len(events), 2)
        self.assertEqual({f['value']['round'] for f in events}, {'种子轮', 'A轮'})
        self.assertEqual({f['value']['amount_original'] for f in events}, {'数千万元人民币', '数亿元人民币'})
        self.assertEqual(facts(article('合成科技累计完成十亿元人民币融资。'), 'funding_event'), [])

    def test_denial_future_and_rumour_do_not_become_closed_rounds(self):
        for text in ('合成科技计划完成数亿元A轮融资。', '合成科技尚未完成近亿元A轮融资。',
                     '合成科技否认完成亿元A轮融资。', '合成科技拟获得数亿元B轮融资。'):
            self.assertEqual(facts(article(text), 'funding_event'), [], text)

    def test_ambiguous_multi_company_context_not_assigned(self):
        data = article('合成科技与另一智能就市场问题展开讨论。随后宣布完成近亿元A轮融资。')
        self.assertEqual(facts(data, 'funding_event'), [])

    def test_currency_and_date_not_guessed(self):
        event = facts(article('合成科技完成数亿元A轮融资。'), 'funding_event')[0]
        self.assertIsNone(event['value']['currency'])
        self.assertIsNone(event['value']['event_date'])
        event = facts(article('2026年10月2日，合成科技完成数亿元人民币A轮融资，投后估值为十亿元人民币。'), 'funding_event')[0]
        self.assertEqual(event['value']['event_date'], '2026年10月2日')
        self.assertEqual(event['value']['post_money_valuation'], '十亿元人民币')

    def test_people_claim_has_no_automatic_author_join(self):
        data = article('合成科技创始人张三，此前曾任样例集团工程师，毕业于示例大学。')
        team = facts(data, 'team_member')[0]
        self.assertEqual(team['value']['name'], '张三')
        self.assertFalse(team['value']['identity_verified'])
        self.assertIsNone(team['value']['paper_author_link'])
        self.assertEqual(len(facts(data, 'team_background')), 1)

    def test_market_context_is_kept_and_unknowns_explicit(self):
        data = article('2025年中国具身智能市场规模达到数百亿元人民币，按终端销售额口径统计，同比增长25%。')
        market = facts(data, 'market_size')[0]
        self.assertEqual(market['value']['amount_original'], '数百亿元人民币')
        self.assertEqual(market['value']['time'], '2025年')
        self.assertEqual(market['value']['scope'], '中国')
        self.assertEqual(market['value']['unit'], '人民币')
        self.assertIn('口径', market['value']['basis'])
        missing = facts(article('具身智能市场规模达到数百亿元。'), 'market_size')[0]
        self.assertEqual(set(missing['value']['missing_context']), {'time', 'scope', 'basis'})

    def test_opinion_stays_attributed_and_multiple_facts_survive(self):
        data = article('张三认为，具身智能将采用端到端模型，未来仍面临技术挑战。',
                       '工信部发布《机器人产业发展规划》，推动产业链上下游协同。')
        result = extractor.extract(data)
        views = [f for f in result['facts'] if f['field'] == 'attributed_viewpoint']
        self.assertEqual(views[0]['speaker'], '张三')
        self.assertEqual(views[0]['fact_type'], 'opinion')
        self.assertTrue({'technology_route', 'policy_event', 'supply_chain'} <= {f['field'] for f in result['facts']})

    def test_every_quote_is_exact_and_identifiers_stable(self):
        data = article('合成科技完成近亿元A轮融资。合成科技采用端到端模型。')
        one, two = extractor.extract(data), extractor.extract(data)
        self.assertTrue(one['facts'])
        by_id = {p['id']: p['text'] for p in data['paragraphs']}
        for fact in one['facts']:
            self.assertIn(fact['quote'], by_id[fact['paragraph_id']])
            self.assertEqual(fact['source_url'], data['url'])
            self.assertEqual(fact['verification_status'], 'source_reported')
        self.assertEqual([f['fingerprint'] for f in one['facts']], [f['fingerprint'] for f in two['facts']])

    def test_no_model_calls_without_both_opt_ins(self):
        with patch.dict(os.environ, {'WI_MODEL_ENABLED': '1', 'WI_MODEL_BASE_URL': 'https://example.org/v1', 'WI_MODEL_API_KEY': 'synthetic', 'WI_MODEL_NAME': 'synthetic'}):
            with patch('httpx.post') as post:
                extractor.extract(article('合成科技完成近亿元A轮融资。'))
                post.assert_not_called()

    def test_model_values_must_be_grounded_not_just_evidence_quote(self):
        self.assertFalse(extractor._grounded({'revenue': '90亿元'}, '合成科技完成近亿元A轮融资。'))
        self.assertTrue(extractor._grounded({'amount_original': '近亿元', 'valuation': None}, '合成科技完成近亿元A轮融资。'))

    def test_registered_name_explicit_alias_and_multi_company_ceos(self):
        data = article('瑞莱智慧发起设立「北京生数科技有限公司」（简称生数科技）。',
                       '生数科技成立于2023年3月。生数科技已完成近亿元人民币天使轮融资，本轮融资由蚂蚁集团领投，BV百度风投、卓源资本跟投，目前估值已达1亿美金。',
                       '瑞莱智慧 CEO田天表示，本次发起设立生数科技具有战略意义。',
                       '瑞莱智慧研发团队核心成员在人工智能领域顶会上发表论文数百篇。',
                       '生数科技 CEO唐家渝表示，底层核心技术很重要。')
        result = extractor.extract(data)
        self.assertEqual({c['name'] for c in result['companies']}, {'生数科技', '瑞莱智慧'})
        company = next(c for c in result['companies'] if c['name'] == '生数科技')
        self.assertEqual(company['legal_name'], '北京生数科技有限公司')
        people = {(f['entity_name'], f['value']['name']) for f in result['facts'] if f['field'] == 'team_member'}
        self.assertEqual(people, {('瑞莱智慧', '田天'), ('生数科技', '唐家渝')})
        funding = facts(data, 'funding_event')[0]
        self.assertEqual(funding['value']['investors'][1]['standard_name'], '百度风投')
        self.assertIsNone(funding['value']['post_money_valuation'])
        self.assertEqual(facts(data, 'valuation_disclosure')[0]['value']['reported_value'], '1亿美金')

    def test_natural_language_robot_or_ai_not_company(self):
        data = article('关键在于机器人如何将多个动作连接成完整过程。',
                       '用户通过它交付目标。LINK可以统筹调度多台机器人。',
                       '研发团队核心成员在人工智能领域发表论文。')
        result = extractor.extract(data)
        self.assertEqual(result['companies'], [])
        self.assertFalse(any(f['track'] == 'startup' for f in result['facts']))

    def test_person_boundaries_stop_at_locatives_not_arbitrary_char_count(self):
        data = article('Meta首席执行官扎克伯格在电话会议中发言。',
                       'OpenAI CEO奥尔特曼表示支持研究。',
                       'Meta CEO首份财报发布。',
                       'SpaceX首席执行官当地时间上周日在平台发文。')
        names = {f['value']['name'] for f in facts(data, 'team_member')}
        self.assertEqual(names, {'扎克伯格', '奥尔特曼'})

    def test_each_role_uses_its_own_explicit_company(self):
        data = article('合成科技CEO陈宇森做客直播间，与极客公园创始人张鹏对话。')
        people = {(f['entity_name'], f['value']['name']) for f in facts(data, 'team_member')}
        self.assertEqual(people, {('合成科技', '陈宇森'), ('极客公园', '张鹏')})

    def test_unresolved_pronouns_and_judgment_nouns_not_named_speakers(self):
        for text in ('对此他表示，服务成本过高。', '这位首席执行官表示支持。',
                     '研究者的判断改变了行业的方向。', '模型可以预测未来。',
                     'AI也在用专家的判断组织工作。', 'M7 Ultra则预计明年推出。'):
            self.assertIsNone(extractor._opinion(text), text)
        self.assertEqual(extractor._opinion('张三认为，技术仍有挑战。'), '张三')
        self.assertEqual(extractor._opinion('Ronnie表示，模型需要验证。'), 'Ronnie')

    def test_invitation_copy_cannot_become_an_industry_entity(self):
        data = article('我们还想邀请产业链上下游更多创业者一起聊聊。', title='AI数据中心互联交流')
        sectors = {f['entity_name'] for f in extractor.extract(data)['facts'] if f['track'] == 'industry'}
        self.assertEqual(sectors, {'AI基础设施'})
        self.assertEqual(extractor._industry('不同于此前行业的发展模式。'), '行业研究')


if __name__ == '__main__':
    unittest.main()
