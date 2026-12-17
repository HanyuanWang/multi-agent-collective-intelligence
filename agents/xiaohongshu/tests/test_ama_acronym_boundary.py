import unittest
from ama_campaign import classify

class AcronymBoundaryTests(unittest.TestCase):
 def test_english_university_is_not_rsi(self):
  self.assertEqual(classify('Ask me anything','I am a University student from England.'),'AMA_AI_SCOPE_UNCONFIRMED')
 def test_names_are_not_vla(self):
  self.assertEqual(classify('AMA','I am Vlad, a travel blogger.'),'AMA_AI_SCOPE_UNCONFIRMED')
 def test_real_acronyms_chinese_context(self):
  for text in ['RSI初创团队','我们的VLA研究','LLM创业','AI4S 材料研发']:
   with self.subTest(text=text):self.assertEqual(classify('AMA',text),'AI_AMA_TITLE_CONFIRMED')
 def test_real_acronyms_english_context(self):
  for text in ['Our RSI startup','VLA models','an LLM team','AI4S research']:
   with self.subTest(text=text):self.assertEqual(classify('Ask me anything',text),'AI_AMA_TITLE_CONFIRMED')
 def test_existing_chinese_scope(self):
  self.assertEqual(classify('创始人 AMA','我们研发具身智能和机器人。'),'AI_AMA_TITLE_CONFIRMED')

if __name__=='__main__':unittest.main()
