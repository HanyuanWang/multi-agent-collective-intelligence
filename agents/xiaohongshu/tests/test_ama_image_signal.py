import unittest
from ama_image_signal import assess

def block(text,image='a',order=0,**kw):return dict(evidence_text=text,image_id=image,reading_order=order,**kw)
class ImageSignalTests(unittest.TestCase):
 def test_orama_logo_fragment_stays_uncertain(self):
  self.assertEqual(assess([block('ORAMA'),block('AMA',order=1),block('HERiZON',order=2)])['status'],'ISOLATED_ACRONYM_REQUIRES_REVIEW')
 def test_brand_substring_is_not_ama(self):
  self.assertEqual(assess([block('ORAMA x HERiZON')])['status'],'NO_AMA_SIGNAL')
 def test_founder_ama_is_a_mention(self):
  self.assertEqual(assess([block('观创始人AMA·小红书纪录片')])['status'],'CONTEXTUAL_AMA_MENTION')
 def test_phrase_across_blocks_in_same_image(self):
  self.assertEqual(assess([block('Ask'),block('Me',order=1),block('Anything',order=2)])['status'],'CONTEXTUAL_AMA_MENTION')
 def test_phrase_is_not_built_across_different_images(self):
  self.assertEqual(assess([block('Ask'),block('Me Anything',image='b')])['status'],'NO_AMA_SIGNAL')
 def test_rejected_ocr_is_preserved_but_not_promoted(self):
  raw=block('AMA',metadata={'ama_signal_review':{'status':'REJECTED'}})
  self.assertEqual(assess([raw])['status'],'NO_AMA_SIGNAL');self.assertEqual(raw['evidence_text'],'AMA')
 def test_unknown_visual_context_not_discarded(self):
  self.assertEqual(assess([block('AMA'),block('AI创业者',order=1)])['status'],'ISOLATED_ACRONYM_REQUIRES_REVIEW')
if __name__=='__main__':unittest.main()
