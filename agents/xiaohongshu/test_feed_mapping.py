import unittest
from feed_mapping import augment
class Tests(unittest.TestCase):
 def test_wrong_note_never_used(self):
  p={'note_id':'a','body':''};self.assertEqual(augment(p,{'noteId':'b','desc':'wrong','time':1735689600000}),[]);self.assertEqual(p['body'],'')
 def test_public_timestamp_and_media_are_separate(self):
  p={'note_id':'a','body':'DOM'};proof=augment(p,{'noteId':'a','desc':'native','time':1735689600000,'image_count':2})
  self.assertEqual(p['body'],'DOM');self.assertEqual(p['material_status'],'MEDIA_UNPROCESSED');self.assertEqual(proof[0]['value'],'2025-01-01T00:00:00+00:00')
 def test_no_timestamp_inference_or_title_body(self):
  p={'note_id':'a','body':''};self.assertEqual(augment(p,{'noteId':'a','title':'title','time':1}),[]);self.assertEqual(p['body'],'')
