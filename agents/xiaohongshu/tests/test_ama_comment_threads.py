import unittest
from ama_comment_threads import merge_metadata

A='a'*24;B='b'*24;C='c'*24
class ThreadTests(unittest.TestCase):
 def test_reply_links_to_observed_root_not_direct_parent(self):
  out=merge_metadata({'reply_parent':'unknown'},{'id':B,'is_reply':True,'thread_root_id':A},'t1')
  self.assertEqual(out['thread_root_id'],A);self.assertEqual(out['reply_parent'],'unknown')
 def test_repeat_observation_is_idempotent(self):
  x={'id':B,'is_reply':True,'thread_root_id':A}
  first=merge_metadata({},x,'t1');self.assertEqual(first,merge_metadata(first,x,'t2'))
 def test_conflict_preserves_both(self):
  first=merge_metadata({},{'id':B,'is_reply':True,'thread_root_id':A},'t1')
  out=merge_metadata(first,{'id':B,'is_reply':True,'thread_root_id':C},'t2')
  self.assertEqual(out['thread_status'],'CONFLICTED');self.assertIsNone(out['thread_root_id'])
  self.assertEqual([v['root_id'] for v in out['thread_root_observations']],[A,C])
 def test_missing_or_invalid_roots_are_not_guessed(self):
  for root in ('',None,'short',B):
   self.assertEqual(merge_metadata({'is_reply':True},{'id':B,'is_reply':True,'thread_root_id':root},'t'),{'is_reply':True})
 def test_top_level_must_match_own_id(self):
  self.assertEqual(merge_metadata({}, {'id':A,'is_reply':False,'thread_root_id':B},'t'),{})
  self.assertEqual(merge_metadata({}, {'id':A,'is_reply':False,'thread_root_id':A},'t')['thread_root_id'],A)
if __name__=='__main__':unittest.main()
