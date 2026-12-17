import unittest
from browser_cdp import CDP,BrowserBlocked
from text_analysis import date_from_display
from identity import event_key
class BrowserSafetyTests(unittest.TestCase):
 def test_verification_latches(self):
  for state in [{'url':'https://www.rednote.com/website-login/captcha'},{'login':True,'url':'https://www.xiaohongshu.com/explore'},{'notes':False,'text':'访问频繁'}]:
   with self.assertRaises(BrowserBlocked):CDP.check(state)
 def test_no_text_false_positive(self):CDP.check({'notes':True,'text':'这篇讨论验证码技术','url':'https://www.xiaohongshu.com/explore/abc'})
 def test_date_no_guess(self):
  self.assertIsNone(date_from_display('10-14 广东'));self.assertIsNone(date_from_display('1小时前 北京'))
  self.assertEqual(date_from_display('编辑于 2025-03-12 上海'),'2025-03-12T00:00:00+08:00')
 def test_no_fundraising_merge(self):self.assertIsNone(event_key('a','fundraising','A轮','2025-01-01','100万','CNY',[]))
if __name__=='__main__':unittest.main()
