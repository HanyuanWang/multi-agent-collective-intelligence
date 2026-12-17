import unittest
from wechat_event_identity import identity
class IdentityTests(unittest.TestCase):
 def test_same_round_month_different_announcements_do_not_merge(self):
  v={'round':'A轮'}
  self.assertNotEqual(identity('x',v,'2026-11-01','测试企业完成A轮融资。'),identity('x',v,'2026-11-22','测试企业追加完成A轮融资。'))
 def test_publication_day_not_event_day(self):
  v={'round':'A轮','investor_roles':[{'name':'测试资本'}]}
  self.assertNotEqual(identity('x',v,'2026-11-01','公告一'),identity('x',v,'2026-11-01','公告二'))
 def test_explicit_identity_cross_source(self):
  v={'round':'A轮','event_date':'2026-11-01','investor_roles':[{'name':'测试资本'}]}
  self.assertEqual(identity('x',v,'2026-11-02','公告一'),identity('x',v,'2026-11-03','公告二'))
 def test_closings_not_merged(self):
  v={'round':'A轮','event_date':'2026-11-01','investor_roles':[{'name':'测试资本'}]}
  self.assertNotEqual(identity('x',v,'2026-11-01','首期交割'),identity('x',v,'2026-11-01','第二期交割'))
 def test_missing_investors_no_merge(self):
  v={'round':'A轮','event_date':'2026-11-01'}
  self.assertNotEqual(identity('x',v,'2026-11-01','公告一'),identity('x',v,'2026-11-01','公告二'))
if __name__=='__main__':unittest.main()
