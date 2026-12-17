import copy,sys,unittest
from pathlib import Path
sys.path[:0]=[str(Path(__file__).resolve().parents[2]/'.local-deps'),str(Path(__file__).resolve().parents[1])]
from wi_body_recovery import article_eligibility


def doc(parts):
    paragraphs=[{'id':'p'+str(i+1),'kind':kind,'text':text} for i,(kind,text) in enumerate(parts)]
    return {'url':'https://any-public.example/item','title':'A title','paragraphs':paragraphs,'markdown':'\n\n'.join(text for _,text in parts)}


class ArticleEligibilityTests(unittest.TestCase):
    def test_real_split_bond_cover_and_fiduciary_disclosure_not_article(self):
        d=doc([('p','北京首都科技发展集团有限公司'),('p','2026 年面向专业投资者公开发行科技创'),
            ('p','新公司债券（第一期）募集说明书'),('p','发行金额 不超过人民币 3 亿元（含 3 亿元）'),
            ('p','主承销商/受托管理人/簿记管理人：东方证券股份有限公司'),('p','发行人承诺将及时、公平地履行信息披露义务。')])
        before=copy.deepcopy(d);r=article_eligibility(d)
        self.assertIs(r['article_eligible'],False);self.assertEqual(r['record_type'],'REGULATORY_FILING')
        self.assertEqual(d,before);self.assertTrue(all(q in d['markdown'] for q in r['evidence_quotes']))

    def test_news_reporting_bond_does_not_become_filing(self):
        r=article_eligibility(doc([('p','记者了解到，甲公司公布公司债券募集说明书。'),('p','公司计划面向专业投资者公开发行，实际用途仍待核实。')]))
        self.assertIsNot(r['article_eligible'],False)

    def test_journalistic_article_quoting_disclosure_keeps_its_genre(self):
        d=doc([('p','记者了解到，这家公司近日披露了债券资料。'),('p','公司债券第一期募集说明书显示：面向专业投资者公开发行。'),
               ('p','主承销商对募集说明书进行了核查，发行人承诺信息真实。')])
        self.assertIs(article_eligibility(d)['article_eligible'],True)

    def test_real_profile_stars_tables_and_social_self_identity(self):
        parts=[('h3','AI不止语'),('p','做 AI 工具，也讲 AI 实战。\n公众号 / 抖音 / 视频号同名 AI不止语 ，X（Twitter） @jnMetaCode。'),
               ('h4','最近在做'),('h4','本地 Agent 工具箱'),('h4','教程 · 创作')]
        parts += [('th','Stars'),('th','项目')]+[('td','工具 '+str(i)) for i in range(8)]+[('th','Stars')]+[('td','项目 '+str(i)) for i in range(5)]
        d=doc(parts);d['title']='jnMetaCode - Overview';r=article_eligibility(d)
        self.assertIs(r['article_eligible'],False);self.assertEqual(r['kind'],'PRODUCT_LANDING')
        self.assertTrue(all(q in d['markdown'] for q in r['evidence_quotes']))
        d['title']='本周AI开源项目观察'
        self.assertIsNone(article_eligibility(d)['article_eligible'])

    def test_a_benchmark_table_without_profile_is_not_excluded(self):
        d=doc([('h1','公开模型Benchmark'),('p','研究比较模型推理能力。')]+[('td','Model '+str(i)) for i in range(15)]+[('th','Stars'),('th','Stars')])
        self.assertIsNone(article_eligibility(d)['article_eligible'])

    def test_technical_pdf_report_is_not_bond_filing(self):
        r=article_eligibility(doc([('h1','File Systems for Agents'),('p','How file systems support AI agents.'),('p','A technical report from the engineering team.')]));self.assertIsNone(r['article_eligible'])

    def test_launch_article_with_cta_remains_article(self):
        r=article_eligibility(doc([('p','甲公司今日发布新模型。'),('p','定价与方案如下；免费试用。'),('p','预约演示，开始使用产品。')]))
        self.assertIs(r['article_eligible'],True)

    def test_no_text_is_unknown_and_title_or_url_cannot_exclude(self):
        r=article_eligibility({'url':'https://exchange.example/stock.pdf','title':'募集说明书','paragraphs':[]})
        self.assertIsNone(r['article_eligible']);self.assertEqual(r['evidence_quotes'],[])

    def test_commercial_landing_requires_multiple_body_signals(self):
        r=article_eligibility(doc([('h1','Our product'),('p','Pricing and plans'),('p','Try for free'),('p','Book a demo')]))
        self.assertIs(r['article_eligible'],False)
        self.assertIsNone(article_eligibility(doc([('p','A product has a pricing link.')]))['article_eligible'])


if __name__=='__main__':unittest.main()
