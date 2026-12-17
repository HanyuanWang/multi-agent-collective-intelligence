"""Real historical failure excerpts plus isolated synthetic role boundaries.

These fixtures are test evidence only and are never inserted into product data.
"""
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import wi_entities as entities
import wi_extract as extract

REAL_ERRORS={
    'the':{'article_id':'dba89741e4464b3fad25fb05650c6e58',
        'quote':'I’m joined by Alvaro Morales, the CEO and co-founder of Orb. Orb raised a $14 million series A just last year.'},
    '正是在不到一个月前':{'article_id':'9cc12406ada745e8bbab5e3c94ad6a29',
        'quote':'特别要指出，这一家独角兽企业，正是在不到一个月前完成了B轮15亿人民币融资的 灵心巧手 。'},
    'inkling是前OpenAI':{'article_id':'b127b9dfb7a24eb4a949a9a84d407c78',
        'quote':'inkling是前OpenAI CTO Mira Murati创立的Thinking Machines Lab发布的首款模型（公司2025年以$120亿估值完成$20亿种子轮）'},
}


def article(text):
    return {'analysis_allowed':True,'integrity_status':'FULL_VERIFIED','url':'https://example.test/synthetic',
            'title':'合成测试','paragraphs':[{'id':'p1','text':text}]}


class EntityAssessmentTests(unittest.TestCase):
    def test_real_corrupt_names_are_not_verified_or_globally_renamed(self):
        for name,row in REAL_ERRORS.items():
            with self.subTest(name=name):
                assessed=entities.assess_entity(name,[row['quote']])
                self.assertEqual(assessed['status'],'INVALID_CANDIDATE')
                self.assertEqual(assessed['raw_name'],name)
                self.assertIsNone(assessed['normalized_name'])
                self.assertFalse(assessed['identity_verified'])
                self.assertEqual(assessed['verified_aliases'],[])
                self.assertFalse(assessed['auto_merge_allowed'])

    def test_real_context_proposes_entities_without_alias_merging(self):
        expected={'the':'Orb','正是在不到一个月前':'灵心巧手','inkling是前OpenAI':'Thinking Machines Lab'}
        for name,target in expected.items():
            with self.subTest(name=name):
                assessed=entities.assess_entity(name,[REAL_ERRORS[name]['quote']])
                self.assertIn(target,{p['name'] for p in assessed['context_entity_proposals']})
                self.assertTrue(all(p['identity_verified'] is False for p in assessed['context_entity_proposals']))

    def test_role_is_not_just_a_capital_name_blacklist(self):
        context='投资科技软件公司Alpha Capital完成500万美元种子轮融资，由Beta Ventures领投。'
        assessed=entities.assess_entity('Alpha Capital',[context])
        self.assertEqual(assessed['entity_type'],'Company')
        self.assertEqual(assessed['role'],'funding_recipient')
        investor=entities.assess_entity('Beta Ventures',[context])
        self.assertEqual(investor['entity_type'],'Investor')
        self.assertNotEqual(investor['role'],'funding_recipient')

    def test_by_company_research_context_is_not_investor_role(self):
        assessed=entities.assess_entity('元化智能',['该手术机器人由元化智能自主研发。元化智能研发团队取得新进展。'])
        self.assertEqual(assessed['entity_type'],'Company')
        self.assertNotEqual(assessed['role'],'investor')

    def test_named_media_university_lab_and_person_keep_separate_types(self):
        cases=[('极客公园','极客公园记者发表报道。','Media'),
               ('示例大学','示例大学团队研究。','University'),
               ('Synthetic Research Lab','Synthetic Research Lab开展研究。','ResearchLab'),
               ('张三','合成科技CEO张三，发表观点。','Person'),
               ('红杉中国合伙人张涵','红杉中国合伙人张涵表示支持。','Person'),
               ('ModelOne','ModelOne是Example Corp发布的首款模型。','Product')]
        for name,context,kind in cases:
            with self.subTest(name=name):self.assertEqual(entities.assess_entity(name,[context])['entity_type'],kind)

    def test_unknown_generic_concept_is_pending_not_a_false_fact_verdict(self):
        row=entities.assess_entity('数据',['数据支撑模型研究。'])
        self.assertEqual(row['status'],'NEEDS_REVIEW')
        self.assertFalse(row['identity_verified'])

    def test_similar_names_are_not_merged_or_claimed_as_aliases(self):
        a=entities.assess_entity('Synthetic AI',['Synthetic AI是一家初创公司。'])
        b=entities.assess_entity('SyntheticAI Labs',['SyntheticAI Labs是一家初创公司。'])
        self.assertNotEqual(a['normalized_name'],b['normalized_name'])
        self.assertEqual(a['verified_aliases'],b['verified_aliases'])
        self.assertFalse(a['auto_merge_allowed'])

    def test_each_context_of_generic_raw_id_keeps_its_own_company_proposal(self):
        a=entities.assess_entity('the',['the CEO of Orb.'])
        b=entities.assess_entity('the',['the CEO of Example Corp.'])
        self.assertNotEqual(a['context_entity_proposals'],b['context_entity_proposals'])
        self.assertIsNone(a['normalized_name']);self.assertIsNone(b['normalized_name'])


class MoneyAndFundingTests(unittest.TestCase):
    def test_amount_units_and_qualifiers_are_preserved(self):
        cases={'500万美元':'5000000','$20亿':'2000000000','十亿元人民币':'1000000000',
               '15亿人民币':'1500000000','US$1.2 billion':'1200000000.0'}
        for raw,expected in cases.items():
            with self.subTest(raw=raw):
                normalized=entities.normalize_money(raw)
                self.assertEqual(__import__('decimal').Decimal(normalized['amount_base']),__import__('decimal').Decimal(expected))
                self.assertEqual(normalized['original'],raw)
        near=entities.normalize_money('近亿元人民币')
        self.assertEqual(near['precision'],'approximate')
        self.assertIsNone(near['lower_bound'])
        vague=entities.normalize_money('数千万元人民币')
        self.assertIsNone(vague['amount_base']);self.assertEqual(vague['precision'],'vague')

    def test_bare_dollar_currency_and_missing_date_are_not_invented(self):
        money=entities.normalize_money('$25 million')
        self.assertIsNone(money['currency'])
        self.assertIn('ambiguous_dollar_symbol',money['issues'])
        row=entities.funding_claims({'company_name':'Orb','amount_original':'$25 million','round':'series B'},['Orb raised a $25 million series B.'])
        self.assertIsNone(row['normalized']['event_date'])
        self.assertFalse(row['normalized']['event_date_inferred'])

    def test_valuation_is_not_promoted_to_financing_amount(self):
        row=entities.funding_claims({'company_name':'Example','amount_original':'3亿元人民币','round':'A轮'},
                                   ['Example以3亿元人民币估值完成A轮融资。'])
        self.assertIn('reported_amount_is_valuation_in_original_context',row['issues'])
        events=extract.extract(article('合成科技完成2亿美元估值的A轮融资。'))['facts']
        funding=[f for f in events if f['field']=='funding_event']
        self.assertEqual(len(funding),1)
        self.assertIsNone(funding[0]['value']['amount_original'])

    def test_historical_lost_billion_scale_gets_literal_proposal_not_silent_overwrite(self):
        raw={'company_name':'inkling是前OpenAI','amount_original':'$20','round':'种子轮'}
        result=entities.funding_claims(raw,[REAL_ERRORS['inkling是前OpenAI']['quote']])
        self.assertEqual(result['original'],raw)
        self.assertIn('raw_amount_missing_disclosed_scale',result['issues'])
        self.assertNotIn('reported_amount_is_valuation_in_original_context',result['issues'])
        proposal=result['normalized']['amount_proposal_from_context']
        self.assertEqual(proposal['original'],'$20亿')
        self.assertEqual(proposal['normalized']['amount_base'],'2000000000')
        self.assertEqual(proposal['verification_status'],'UNVERIFIED')

    def test_founding_year_is_not_financing_year(self):
        a=extract.extract(article('合成科技成立于2021年，于2025年完成5000万元人民币A轮融资。'))
        event=next(f for f in a['facts'] if f['field']=='funding_event')
        self.assertEqual(event['value']['event_date'],'2025年')
        b=extract.extract(article('合成科技成立于2021年，完成5000万元人民币A轮融资。'))
        event=next(f for f in b['facts'] if f['field']=='funding_event')
        self.assertIsNone(event['value']['event_date'])

    def test_project_financing_is_retained_separately_not_venture_capital(self):
        text='尽管这笔融资几个月来一直被称为“已关闭”，它似乎直到最近才完成了用于 Stargate Wisconsin 和 Shackelford 的 380 亿美元项目融资。'
        result=extract.extract(article(text))
        self.assertFalse(any(f['field']=='funding_event' for f in result['facts']))
        project=next(f for f in result['facts'] if f['field']=='project_financing_disclosure')
        self.assertEqual(project['quote'],text)
        self.assertFalse(project['value']['is_venture_round'])
        self.assertEqual(project['value']['amount_mentions'][0]['amount_base'],'38000000000')
        self.assertFalse(any(f['field']=='funding_event' for f in extract.extract(article('Oracle完成380亿美元项目融资。'))['facts']))
        review=entities.funding_claims({'company_name':'它似乎直到最近才','amount_original':'380 亿美元'},[text])
        self.assertEqual(review['claim_kind'],'project_financing')

    def test_spaced_round_name_keeps_raw_and_canonical_value(self):
        result=extract.extract(article('脑虎科技完成 7 亿元 B 轮融资。'))
        event=next(f for f in result['facts'] if f['field']=='funding_event')
        self.assertEqual(event['value']['round'],'B 轮')
        self.assertEqual(event['value']['round_normalized'],'B轮')
        self.assertEqual(event['value']['amount_original'],'7 亿元')

    def test_cumulative_planned_and_fund_scale_are_not_closed_company_rounds(self):
        cases=[('累计融资达到10亿元人民币','cumulative_financing'),
               ('合成科技计划完成2亿元融资','planned_or_unconfirmed'),
               ('投资机构完成新基金募集10亿美元','fund_raise')]
        for quote,kind in cases:
            with self.subTest(kind=kind):
                result=entities.funding_claims({'amount_original':'10亿元人民币'},[quote])
                self.assertEqual(result['claim_kind'],kind)
                self.assertEqual(result['status'],'NEEDS_REVIEW')

    def test_dedupe_needs_identity_and_date_or_exact_source_group(self):
        event={'round':'A轮','event_date':'2025-03-01','amount_original':'近亿元人民币'}
        self.assertEqual(entities.funding_event_key('id-a',event,'report-1'),entities.funding_event_key('id-a',event,'report-2'))
        self.assertNotEqual(entities.funding_event_key('id-a',event),entities.funding_event_key('id-b',event))
        self.assertNotEqual(entities.funding_event_key('id-a',{'round':'A轮'},'report-1'),entities.funding_event_key('id-a',{'round':'A轮'},'report-2'))
        with self.assertRaises(ValueError):entities.funding_event_key(None,event,'report-1')
        with self.assertRaises(ValueError):entities.funding_event_key('id-a',{'round':'A轮'})

    def test_real_funding_subjects_and_units_regression(self):
        orb=extract.extract(article(REAL_ERRORS['the']['quote']))
        self.assertNotIn('the',{c['name'] for c in orb['companies']})
        self.assertIn('Orb',{c['name'] for c in orb['companies']})
        events=[f for f in orb['facts'] if f['field']=='funding_event']
        self.assertEqual(events[0]['entity_name'],'Orb')
        self.assertEqual(events[0]['value']['amount_original'],'$14 million')
        lingxin=extract.extract(article(REAL_ERRORS['正是在不到一个月前']['quote']))
        self.assertNotIn('正是在不到一个月前',{c['name'] for c in lingxin['companies']})
        event=next(f for f in lingxin['facts'] if f['field']=='funding_event')
        self.assertEqual(event['entity_name'],'灵心巧手')
        self.assertEqual(event['value']['amount_original'],'15亿人民币')
        thinking=extract.extract(article(REAL_ERRORS['inkling是前OpenAI']['quote']))
        self.assertNotIn('inkling是前OpenAI',{c['name'] for c in thinking['companies']})
        event=next(f for f in thinking['facts'] if f['field']=='funding_event')
        self.assertEqual(event['entity_name'],'Thinking Machines Lab')
        self.assertEqual(event['value']['amount_original'],'$20亿')
        self.assertEqual(event['value']['amount_normalized']['amount_base'],'2000000000')


if __name__=='__main__':unittest.main()
