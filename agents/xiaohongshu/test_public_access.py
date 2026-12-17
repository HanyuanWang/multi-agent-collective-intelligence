import unittest
from public_verify import public_source_requires_verification

class PublicSourceAccessTests(unittest.TestCase):
 def test_optional_sms_login_does_not_block_public_article(self):
  self.assertFalse(public_source_requires_verification('公开融资新闻','快捷登录\n发送验证码\n公开文章标题\n这是一篇直接包含在公开HTML中的正文。'))
 def test_actual_security_challenge_is_still_blocked(self):
  self.assertTrue(public_source_requires_verification('安全验证','请完成验证码后继续访问'))
  self.assertTrue(public_source_requires_verification('Site','Verify you are human'))
