import importlib.util,unittest
from pathlib import Path
spec=importlib.util.spec_from_file_location('ama_scheduler',(Path(__file__).resolve().parents[1]/'ama_scheduler.py'));module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
choose=module.choose_discovery
def row(i,kind='keyword',active=False,priority=20,due=0):return {'id':i,'kind':kind,'target':i,'has_tab':active,'priority':priority,'next_run':due}
class SchedulerTests(unittest.TestCase):
 def test_existing_high_priority_page_does_not_monopolize(self):
  rows=[row('old',active=True,priority=120,due=20),row('next',active=True,due=10)]
  self.assertEqual(choose(rows,3,2,1,[]),'next')
 def test_new_keyword_gets_slot_before_more_pages(self):
  self.assertEqual(choose([row('old',active=True,priority=120),row('english')],1,1,0,['english']),'english')
 def test_author_channel_gets_turn_after_two_keywords(self):
  self.assertEqual(choose([row('keyword'),row('author','account')],2,2,0,[]),'author')
 def test_no_fourth_discovery_tab(self):
  self.assertIsNone(choose([row('new')],3,2,1,[]))
 def test_known_ama_author_first(self):
  self.assertEqual(choose([row('tag_only','account',priority=25),row('ama_host','account',priority=60)],2,2,0,[]),'ama_host')
 def test_existing_cursor_remains_when_no_fresh_source(self):
  self.assertEqual(choose([row('resume',active=True)],1,22,92,[]),'resume')
if __name__=='__main__':unittest.main()
