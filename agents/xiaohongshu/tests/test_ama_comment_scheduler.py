import unittest
from ama_scheduler import choose_comments

def row(i,active=False,priority=90,due=0):return {'id':i,'has_tab':active,'priority':priority,'next_run':due}
class CommentSchedulerTests(unittest.TestCase):
 def test_long_thread_leaves_one_slot_for_another_author(self):
  self.assertEqual(choose_comments([row('long',True,100),row('fresh')],1),'fresh')
 def test_oldest_open_page_gets_next_turn(self):
  self.assertEqual(choose_comments([row('long',True,100,20),row('other',True,90,10)],2),'other')
 def test_no_third_page_while_existing_pages_are_cooling_down(self):
  self.assertIsNone(choose_comments([row('fresh')],2))
 def test_explicit_ama_before_body_tag_only_when_opening(self):
  self.assertEqual(choose_comments([row('tag',priority=70),row('title',priority=90)],0),'title')
 def test_resume_only_open_page(self):
  self.assertEqual(choose_comments([row('resume',True)],1),'resume')
if __name__=='__main__':unittest.main()
