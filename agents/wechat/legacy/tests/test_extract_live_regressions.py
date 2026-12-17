"""Literal regressions from newly stored articles; never inserted into product DB.

The source URLs and raw record IDs are retained in the acceptance manifest.
These assertions test semantic boundaries, not an expected implementation shape.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wi_extract import extract, _funding
from wi_entities import assess_entity, funding_claims, normalize_money


def document(*texts):
    return {'url': 'https://example.org/isolated-regression-only', 'title': '',
            'analysis_allowed': True, 'integrity_status': 'TEXT_COMPLETE_ASSETS_PARTIAL',
            'paragraphs': [{'id': 'p' + str(i), 'text': x} for i, x in enumerate(texts)]}


def events(result):
    return [f for f in result['facts'] if f['field'] == 'funding_event']


class NewlyCollectedArticleRegressions(unittest.TestCase):
    def test_xsquare_date_is_not_investor(self):
        quote = '时间再往前， 2025年5月12日，自变量完成数亿元A轮融资 ，由美团战投领投，美团龙珠跟投。'
        value = events(extract(document(quote)))[0]['value']
        self.assertEqual(value['event_date'], '2025年5月12日')
        self.assertEqual({x['reported_name'] for x in value['investors']}, {'美团战投', '美团龙珠'})
        self.assertIsNone(value['amount_normalized']['amount_base'])

    def test_xsquare_multiple_plus_rounds_preserved(self):
        a = '更早的2025年2月17日， 自变量完成数亿元Pre-A++轮融资 ，由光速光合、君联资本领投，北京机器人产业投资基金、神骐资本跟投。'
        b = '在A轮之前，自变量还完成了 数亿元Pre-A+++轮 融资，由华映资本领投，云启资本、广发信德跟投。'
        values = [f['value'] for f in events(extract(document(a, b))) ]
        self.assertEqual({v['round_normalized'] for v in values}, {'Pre-A++轮', 'Pre-A+++轮'})
        self.assertEqual(values[0]['event_date'], '2025年2月17日')
        self.assertIsNone(values[1]['event_date'])

    def test_denominations_and_fifth_financing_do_not_invent_one_hundred_million(self):
        for raw in ('亿元', '亿元级', '万元', '百万美元'):
            with self.subTest(raw=raw):
                value = normalize_money(raw)
                self.assertIsNone(value['amount_base'])
                self.assertIn('missing_numeric_coefficient', value['issues'])
        quote = '这一轮融资也有两个显著信号：一是阿里云首次明确布局具身智能赛道；二是，这是自变量第五次完成亿元级融资。'
        self.assertEqual(events(extract(document(quote))), [])
        self.assertEqual(normalize_money('近亿元人民币')['precision'], 'approximate')

    def test_spirit_two_round_total_and_its_headline_are_not_single_rounds(self):
        headline = '千寻智能完成近20亿融资，顶级资本天团联合押注，估值强势破百亿'
        quote = '具身智能头部企业千寻智能连续完成两轮融资近20亿元，融资阵容覆盖云锋基金、红杉中国等超一线机构，TCL创投等产业资本。'
        result = extract(document(headline, quote))
        self.assertEqual(events(result), [])
        aggregate = [f for f in result['facts'] if f['field'] == 'funding_aggregate_disclosure']
        self.assertTrue(aggregate)
        self.assertTrue(all(f['value']['is_single_round'] is False for f in aggregate))
        review = funding_claims({'company_name': '千寻智能', 'amount_original': '近20亿元'}, [quote])
        self.assertEqual(review['claim_kind'], 'aggregate_financing')
        separate = funding_claims({'company_name': '千寻智能', 'amount_original': '5.28亿元', 'round': 'Pre-A轮'},
                                  [quote, '千寻智能完成5.28亿元Pre-A轮融资。'])
        self.assertEqual(separate['claim_kind'], 'reported_single_round')

    def test_product_descriptor_does_not_become_legal_company(self):
        quote = '近期，知名AI代码编辑器Cursor完成了高达23亿美元的D轮融资，年化收入突破10亿美元。'
        result = extract(document(quote))
        self.assertEqual(result['companies'], [])
        self.assertEqual(events(result), [])
        self.assertEqual(assess_entity('知名AI代码编辑器Cursor', [quote])['entity_type'], 'Product')
        retained = [f for f in result['facts'] if f['field'] == 'product_linked_funding_disclosure']
        self.assertEqual(retained[0]['quote'], quote)
        self.assertTrue(retained[0]['value']['recipient_identity_unresolved'])

    def test_moonshot_round_amount_and_valuation_remain_different(self):
        quote = '据了解，本轮融资投前估值接近48亿美元，而不到一个月前，月之暗面完成5亿美元C轮融资，投后估值43亿美元。'
        value = events(extract(document(quote)))[0]['value']
        self.assertEqual(value['amount_original'], '5亿美元')
        self.assertEqual(value['post_money_valuation'], '43亿美元')
        self.assertIsNone(value['event_date'])

    def test_zhipu_explicit_financing_amount_is_not_valuation_or_year_ordinal(self):
        a = '9月5日，创立仅5年的AI大模型公司智谱AI宣布完成新一轮融资，融资规模数十亿元，由中关村科学城领投，它是北京市海淀区政府设立的投资平台。'
        b = '这是智谱AI今年完成的第三轮融资。'
        funding = _funding(a, '智谱', a)
        self.assertEqual(len(funding), 1)
        self.assertEqual(funding[0]['amount_original'], '数十亿元')
        self.assertIsNone(funding[0]['amount_normalized']['amount_base'])
        self.assertEqual(funding[0]['event_date'], '9月5日')
        self.assertEqual(_funding(b, '智谱', b), [])

    def test_cumulative_narrative_fragments_are_not_companies(self):
        for name in ('已累计', '在经历早期产品爆发式增长并总计', '将重心从追求用户增长'):
            self.assertEqual(assess_entity(name, [name + '完成融资。'])['entity_type'], 'Other')


if __name__ == '__main__':
    unittest.main()
