import unittest
from search_traversal import traverse,STATE_JS,SCROLL_JS
from browser_cdp import BrowserBlocked

class Page:
 def __init__(self,batches,blocked_at=None):self.batches=batches;self.i=0;self.moves=0;self.blocked_at=blocked_at
 def evaluate(self,js):
  if js==STATE_JS:return {'url':'https://www.xiaohongshu.com/security' if self.i==self.blocked_at else 'https://www.xiaohongshu.com/search_result','notes':True}
  if js==SCROLL_JS:self.i=min(self.i+1,len(self.batches)-1);self.moves+=1;return {'before':self.moves-1,'after':self.moves}
  return [{'note_id':x} for x in self.batches[self.i]]
class Tests(unittest.TestCase):
 def test_replay_saved_before_advance(self):
  p=Page([['a'],['b'],['c']]);saved=[]
  r=traverse(p,'READ',lambda rows,obs:saved.append((rows,obs)),resume=1,budget=2,sleep=lambda _:None)
  self.assertEqual([x[0][0]['note_id'] for x in saved],['a','b','c']);self.assertEqual(saved[0][1]['phase'],'replay');self.assertFalse(r['historical_complete'])
 def test_failed_commit_stops_scroll(self):
  p=Page([['a']])
  def fail(*args):raise RuntimeError('database failed')
  with self.assertRaises(RuntimeError):traverse(p,'READ',fail,sleep=lambda _:None)
  self.assertEqual(p.moves,0)
 def test_no_growth_is_depth_limited(self):
  r=traverse(Page([['a'],['a'],['a']]),'READ',lambda *args:None,budget=8,sleep=lambda _:None)
  self.assertEqual(r['reason'],'SEARCH_DEPTH_LIMITED');self.assertEqual(r['unique_observed'],1)
 def test_block_preserves_prior_batch(self):
  saved=[];p=Page([['a'],['b']],blocked_at=1)
  with self.assertRaises(BrowserBlocked):traverse(p,'READ',lambda rows,obs:saved.extend(rows),budget=2,sleep=lambda _:None)
  self.assertEqual(saved,[{'note_id':'a'}])
