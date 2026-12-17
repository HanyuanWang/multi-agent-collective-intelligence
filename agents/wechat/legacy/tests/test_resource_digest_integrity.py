"""Concrete resource, newsletter-digest and introduction false-full regressions."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[2]/'.local-deps'),str(Path(__file__).resolve().parents[1])]
import wi_acquisition as acq
import wi_recovery as recovery

ARTICLE='<title>Actual announcement</title><article><p>The laboratory is recruiting a research engineer.</p><p>Apply with a resume before Friday.</p></article>'


class ResourceDigestIntegrityTests(unittest.TestCase):
    def test_pdf_viewer_loading_placeholder_is_not_document_fulltext(self):
        viewer='<div class="pdf-viewer" data-pdf-url="/wp-content/report.pdf"><canvas></canvas><p>Loading…</p><p>–</p></div>'
        markup='<title>File Systems for Agents</title><article>'+viewer+'</article>'
        url='https://lsvp.com/stories/filesystemsforagents/'
        row=acq.parse_document(markup,url,'official')
        self.assertFalse(row['analysis_allowed'])
        self.assertFalse(row['integrity_checks']['not_unread_document_placeholder'])
        self.assertEqual(row['metadata']['completeness_scope'],'UNREAD_DOCUMENT_PLACEHOLDER')
        self.assertEqual(row['integrity_status'],'PARTIAL_CONTENT')
        self.assertEqual(row['assets'][0]['url'],'https://lsvp.com/wp-content/report.pdf')
        self.assertFalse(row['assets'][0]['verified'])
        full=acq.parse_document(markup.replace(viewer,'<p>The full report argument.</p><p>The evidence and conclusion.</p>'+viewer),url,'official')
        self.assertTrue(full['analysis_allowed'])
        self.assertTrue(full['integrity_checks']['not_unread_document_placeholder'])

    def test_microsoft_and_hai_resource_pages_are_not_article_fulltext(self):
        paths=('theme/biomedical-ml','theme/machine-learning-statistics','product/microsoft-premonition',
               'collaboration/microsoft-turing-academic-program','group/biomedical-ml','lab/cambridge',
               'people/researcher','project/project-one')
        urls=['https://www.microsoft.com/en-us/research/'+p+'/' for p in paths]
        urls+=['https://hai.stanford.edu/research/grant-programs/one','https://hai.stanford.edu/fellowship-programs/one']
        for url in urls:
            with self.subTest(url=url):
                row=acq.parse_document(ARTICLE,url,'official')
                self.assertFalse(row['analysis_allowed'])
                self.assertFalse(row['integrity_checks']['not_directory_page'])
                self.assertEqual(row['integrity_status'],'PARTIAL_CONTENT')

    def test_actual_microsoft_blogs_and_complete_short_announcements_remain_complete(self):
        for url in ('https://www.microsoft.com/en-us/research/blog/microsoft-at-cvpr-2024/',
                    'https://www.microsoft.com/en-us/research/blog/fs-mol/',
                    'https://example.test/news/research-engineer-opening/'):
            with self.subTest(url=url):
                row=acq.parse_document(ARTICLE,url,'official')
                self.assertTrue(row['analysis_allowed'])
                self.assertEqual(row['integrity_status'],'FULL_VERIFIED')

    def test_three_distinct_teaser_cards_make_a_newsletter_digest_not_fulltext(self):
        cards=''.join('<div class="nl-story"><h3>Article '+str(i)+'</h3><p>A summary.</p>'
                      '<a href="/stories/actual-'+str(i)+'/">Read more</a></div>' for i in range(3))
        row=acq.parse_document('<title>Newsletter</title><article><h1>Edition</h1>'+cards+'</article>',
                               'https://lsvp.com/newsletter/2024-09/','official')
        self.assertFalse(row['analysis_allowed'])
        self.assertFalse(row['integrity_checks']['not_digest_index'])
        self.assertEqual(row['metadata']['completeness_scope'],'DIGEST_INDEX')
        self.assertEqual(row['metadata']['digest_evidence']['distinct_teaser_destinations'],3)
        self.assertIn('/stories/actual-0/',row['html'])
        self.assertEqual(len(row['links']),3)

    def test_a_single_read_more_destination_does_not_make_a_full_newsletter_incomplete(self):
        cards=''.join('<div><h3>Reference</h3><p>Reference description.</p><a href="/stories/reference/">Read more</a></div>' for _ in range(6))
        row=acq.parse_document('<title>Complete essay</title><article><p>Essay argument.</p><p>Its conclusion.</p>'+cards+'</article>',
                               'https://lsvp.com/newsletter/a-complete-essay/','official')
        self.assertTrue(row['analysis_allowed'])
        self.assertTrue(row['integrity_checks']['not_digest_index'])

    def test_jpm_intro_sidebar_is_explicitly_incomplete_without_a_global_length_threshold(self):
        html='<title>2026 forecasts</title><article class="cmp-article-side-panel-container"><section class="cmp-article-side-panel-content">'
        html+='<p class="eyebrow">Markets and Economy</p><h1>2026 forecasts</h1><p class="date">July 08, 2026</p>'
        html+='<p class="description">Dive into in-depth outlooks and forecasts from our analysts.</p></section></article>'
        url='https://www.jpmorgan.com/insights/markets-and-economy/outlook/predictions-and-forecasts'
        row=acq.parse_document(html,url,'official')
        self.assertFalse(row['analysis_allowed'])
        self.assertFalse(row['integrity_checks']['not_intro_only'])
        self.assertEqual(row['metadata']['completeness_scope'],'INTRO_ONLY')
        self.assertEqual(row['integrity_status'],'PARTIAL_CONTENT')
        full=acq.parse_document(html.replace('</section>','<p class="body-copy">The analysis and its supporting evidence follow here.</p></section>'),url,'official')
        self.assertTrue(full['analysis_allowed'])

    def test_complete_lightspeed_reports_are_not_reclassified_by_article_url_shape(self):
        urls=['https://lsvp.com/cyber60-2024-2025/','https://lsvp.com/global-opportunity/',
              'https://lsvp.com/research-to-reality/']
        for url in urls:
            with self.subTest(url=url):self.assertTrue(acq.parse_document(ARTICLE,url,'official')['analysis_allowed'])
        with patch.object(recovery.db,'rows',return_value=[{'url':u} for u in urls]),\
             patch.object(recovery.db,'save_article') as save:
            self.assertEqual(recovery.revalidate_stored_indexes()['corrected'],[])
        save.assert_not_called()


if __name__=='__main__':unittest.main()
