import unittest
from wi_acquisition import parse_document

class StaticHiddenBodyTests(unittest.TestCase):
    def parse(self,markup):
        return parse_document('<html><title>真实研究</title><article>'+markup+'</article></html>',
                              'https://example.org/research/one','official')
    def test_hidden_recommendations_with_important_and_nested_nodes(self):
        doc=self.parse('<p>作者正文包含实际技术结论与数据。</p>'
            '<div class="seo_data_list" style="display:none!important;height:0!important;overflow:hidden!important;">'
            '<ul><li><a href="/other">苹果一季度iPhone收入852.7亿美元：大中华区营收增长38%</a></li></ul></div>'
            '<p>作者第二段介绍研究方法与限制。</p>')
        text=' '.join(p['text'] for p in doc['paragraphs'])
        self.assertNotIn('852.7',text)
        self.assertIn('研究方法与限制',text)
        self.assertEqual(doc['metadata']['hidden_regions_removed_from_body'],1)
    def test_hidden_attribute_and_spaced_uppercase_declaration(self):
        doc=self.parse('<div hidden><p>隐藏推荐甲</p></div>'
            '<section style=" VISIBILITY : hidden ! important "><p>隐藏推荐乙</p></section>'
            '<p>可见正文甲包含方法。</p><p>可见正文乙包含限制。</p>')
        text=' '.join(p['text'] for p in doc['paragraphs'])
        self.assertNotIn('隐藏推荐',text)
        self.assertEqual(doc['metadata']['hidden_regions_removed_from_body'],2)
    def test_visible_authored_discussion_and_class_names_are_preserved(self):
        doc=self.parse('<p style="display:block!important">作者讨论display:none的网页行为。</p>'
            '<div class="hidden seo_data_list" style="opacity:0.5"><p>作者正文金额852.7亿美元。</p></div>'
            '<p aria-hidden="true">屏幕阅读器排除不代表视觉隐藏。</p>')
        text=' '.join(p['text'] for p in doc['paragraphs'])
        self.assertIn('852.7亿美元',text)
        self.assertIn('display:none',text)
        self.assertIn('视觉隐藏',text)
        self.assertEqual(doc['metadata']['hidden_regions_removed_from_body'],0)

if __name__=='__main__':unittest.main()
