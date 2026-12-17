# Preserve the pinned1.5 prefix while recovering arbitrary readable DOM nodes.
import sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from rt_agent import acquisition as a
namespace=dict(vars(a));exec(compile((ROOT/'tests/fixtures/parse_html_sections15.py.source').read_text('utf-8'),'pinned-sections15-prefix','exec'),namespace)
legacy_parse=namespace['parse_html']
URL='https://arxiv.org/html/2501.12345v1'


def document(extra):
    return ('<article class="ltx_document"><section id="SYNTHETIC"><h1>SYNTHETIC document</h1><p>'+('SYNTHETIC prior paragraph. '*10)+'</p>'+extra+'</section></article>').encode('utf-8')


class ReadableDOMRecoveryTests(unittest.TestCase):
    def verify(self,raw):
        old=legacy_parse(raw,URL,paper=True);new=a.parse_html(raw,URL,paper=True)
        self.assertEqual(old['sections'],new['sections'][:len(old['sections'])])
        coverage=new['coverage']['dom_text_coverage'];self.assertEqual(0,coverage['unrepresented_after_recovery']);self.assertTrue(coverage['all_readable_DOM_text_represented'])
        return new,old

    def test_both_minipage_variants_titles_and_nested_emphasis_recovered(self):
        raw=document('<span id="titleA" class="ltx_inline-block ltx_minipage">Title A</span><span id="A" class="ltx_inline-logical-block ltx_minipage">Logical <em>prompt</em> A.</span><span id="titleB" class="ltx_inline-block ltx_minipage">Title B</span><span id="B" class="ltx_inline-block ltx_minipage">Inline prompt B.</span>')
        new,old=self.verify(raw);extra=new['sections'][len(old['sections']):]
        self.assertEqual({'titleA','A','titleB','B'},{s['locator']['element_id'] for s in extra})
        self.assertTrue(all(s['locator']['type']=='html_recovered_text' for s in extra));self.assertEqual(6,new['coverage']['dom_text_coverage']['recovered_text_nodes'])

    def test_arbitrary_direct_span_text_and_id_container_require_no_known_class(self):
        raw=document('<div id="outer"><span class="unknown-CSS-2027">OUTSIDE_SENTINEL</span> DIRECT_NODE <b>NESTED_BOLD</b></div>')
        new,old=self.verify(raw);extra=new['sections'][len(old['sections']):]
        self.assertEqual(1,len(extra));self.assertEqual('outer',extra[0]['locator']['element_id']);self.assertEqual('OUTSIDE_SENTINEL DIRECT_NODE NESTED_BOLD',extra[0]['text'])

    def test_existing_nested_and_standalone_code_not_duplicated(self):
        raw=document('<p>Existing paragraph <span class="ltx_listing" id="inside"><span class="ltx_listingline">NESTED_CODE_SENTINEL</span></span></p><div class="ltx_listing" id="outside"><span class="ltx_listing_data">DOWNLOAD_CONTROL</span><span class="ltx_listingline">STANDALONE_CODE_SENTINEL</span></div><span id="fresh">ADDITIONAL_PROMPT</span>')
        new,old=self.verify(raw);all_text=' '.join(s['text'] for s in new['sections'])
        self.assertEqual(1,all_text.count('NESTED_CODE_SENTINEL'));self.assertEqual(1,all_text.count('STANDALONE_CODE_SENTINEL'));self.assertNotIn('DOWNLOAD_CONTROL',all_text)
        self.assertEqual(1,new['coverage']['code_listings_parsed']);self.assertEqual(1,len(new['sections'])-len(old['sections']))

    def test_comments_hidden_navigation_scripts_controls_not_recovered(self):
        raw=document('<!--COMMENT_SECRET--><span hidden>HIDDEN_SECRET</span><span aria-hidden="true">ARIA_SECRET</span><nav>NAV_SECRET</nav><script>SCRIPT_SECRET</script><button>BUTTON_SECRET</button><span role="button">ROLE_SECRET</span><span style="display: none">STYLE_SECRET</span><span id="safe">VISIBLE_SENTINEL</span>')
        new,_=self.verify(raw);all_text=' '.join(s['text'] for s in new['sections']);self.assertIn('VISIBLE_SENTINEL',all_text)
        for text in ('COMMENT_SECRET','HIDDEN_SECRET','ARIA_SECRET','NAV_SECRET','SCRIPT_SECRET','BUTTON_SECRET','ROLE_SECRET','STYLE_SECRET'):self.assertNotIn(text,all_text)

    def test_control_only_nodes_excluded_and_readable_whitespace_preserved(self):
        raw=document('<span>\x01\x7f</span><span id="clean">left\nright\tend\x01</span>'.replace('\\x01','\x01').replace('\\x7f','\x7f').replace('\\n','\n').replace('\\t','\t'))
        new,old=self.verify(raw);extra=new['sections'][len(old['sections']):]
        self.assertEqual(1,len(extra));self.assertEqual('left\nright\tend',extra[0]['text']);self.assertEqual(1,new['coverage']['dom_text_coverage']['control_characters_removed_from_recovery'])

    def test_text_outside_table_cells_is_recovered_and_media_not_claimed_read(self):
        raw=document('<table id="table"><tr><th>Metric</th><td>1.0</td></tr><span>OUTSIDE_CELL_SENTINEL</span></table><img src="SYNTHETIC.png" alt="Unverified figure"/>')
        new,old=self.verify(raw);all_text=' '.join(s['text'] for s in new['sections']);self.assertEqual(1,all_text.count('OUTSIDE_CELL_SENTINEL'))
        self.assertEqual(1,new['coverage']['nontext_image_elements']);self.assertFalse(new['coverage']['figures_visually_verified']);self.assertFalse(new['coverage']['tables_visually_verified'])

    def test_legacy_fallback_is_an_unchanged_prefix_without_duplicate_recovery(self):
        raw=('<article class="ltx_document"><h1>SYNTHETIC</h1><div id="all"><span>'+('Fallback text '*30)+'</span></div></article>').encode()
        new,old=self.verify(raw);self.assertEqual(old['sections'],new['sections']);self.assertEqual(0,new['coverage']['dom_text_coverage']['unrepresented_before_recovery'])


if __name__=='__main__':unittest.main()
