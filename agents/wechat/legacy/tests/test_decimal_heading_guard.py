import unittest
from wi_research_quality import eligibility

class DecimalHeadingGuardTests(unittest.TestCase):
    def test_decimal_financing_titles_are_candidates(self):
        for text in ('爱诗科技完成29.8亿元C轮融资','瑞启深空完成2.2亿元天使轮融资','年营收 5533万 亏 3.45亿','ExampleAI raises $2.5B Series C'):
            with self.subTest(text=text):
                self.assertEqual(eligibility('https://public.example.test/a/1',text),'CANDIDATE_HEADING')

    def test_complete_body_sentence_is_unchanged(self):
        self.assertEqual(eligibility('https://public.example.test/a/1','该公司2025年营收3.5亿元。'),'BODY_QUOTE_SUPPORTED')

    def test_long_reported_context_is_unchanged(self):
        text='招股书显示，该公司2024年、2025年营收分别为735万元、5533万元；2025年毛利为-1330万元，报告列示完整统计期间和财务指标。'
        self.assertEqual(eligibility('https://public.example.test/a/1',text),'BODY_QUOTE_SUPPORTED')

    def test_short_pdf_fragments_are_not_automatically_promoted(self):
        self.assertEqual(eligibility('https://public.example.test/report.pdf','净利润 4.17% 0.93 0.90'),'CANDIDATE_HEADING')

    def test_directory_and_code_guards_preserved(self):
        self.assertEqual(eligibility('https://public.example.test/news','公司融资2.5亿元，欢迎查看。'),'CODE_OR_NAVIGATION')
        self.assertEqual(eligibility('https://public.example.test/a/1','print(3.5); '+'x'*55),'CODE_OR_NAVIGATION')

if __name__=='__main__':unittest.main()
