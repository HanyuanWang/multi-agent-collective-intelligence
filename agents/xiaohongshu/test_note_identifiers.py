import unittest
from note_identifiers import note_id_from_url

class NoteIdentifierTests(unittest.TestCase):
 def test_profile_note_uses_trailing_id(self):
  self.assertEqual(note_id_from_url('https://www.xiaohongshu.com/user/profile/5d3bd3720000000010009926/6937cf87000000001e020584?xsec_source=pc_user'),'6937cf87000000001e020584')
 def test_profile_home_is_not_a_note(self):
  self.assertIsNone(note_id_from_url('https://www.xiaohongshu.com/user/profile/5d3bd3720000000010009926'))
 def test_note_routes_agree(self):
  for route in ['explore','search_result']:
   self.assertEqual(note_id_from_url('https://www.xiaohongshu.com/'+route+'/6937cf87000000001e020584'),'6937cf87000000001e020584')
 def test_untrusted_domain_rejected(self):
  self.assertIsNone(note_id_from_url('https://example.com/explore/6937cf87000000001e020584'))
