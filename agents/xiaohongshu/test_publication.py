import unittest
from publication import select_supported_date

class PublicationProvenanceTests(unittest.TestCase):
 def test_render_time_is_not_publication(self):
  self.assertIsNone(select_supported_date([
   {'locator':'public_jsonld:datePublished','value':'2026-11-03T10:58:21.679Z','label':'published'},
   {'locator':'.note-content .date:text','value':'10-13 北京','label':'published_display'},
  ]))
 def test_explicit_visible_date_overrides_render_metadata(self):
  result=select_supported_date([
   {'locator':'public_jsonld:datePublished','value':'2026-11-03T10:58:21.679Z','label':'published'},
   {'locator':'.note-content .date:text','value':'2025-08-01 北京','label':'published_display'},
  ])
  self.assertTrue(result.startswith('2025-08-01'))
 def test_edited_date_is_not_publication(self):
  self.assertIsNone(select_supported_date([
   {'locator':'.note-content .date:text','value':'编辑于 2025-08-01','label':'modified'},
  ]))
