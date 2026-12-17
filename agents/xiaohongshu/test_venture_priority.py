import unittest
from relevance_rules import discovery_priority
class VenturePriorityTests(unittest.TestCase):
 def test_real_ai_financing_ahead_of_registration_tutorial(self):
  self.assertGreater(discovery_priority('AI芯片公司完成天使轮融资'),discovery_priority('AI创业注册什么公司入门教程'))
 def test_math_startup_ahead_of_lifestyle_startup(self):
  self.assertGreater(discovery_priority('北京大学团队AI4Math离职创业'),discovery_priority('被裁员后咖啡店创业日记'))
 def test_coding_product_kept_without_financing_label(self):
  self.assertGreater(discovery_priority('AI Coding新产品开放测试'),discovery_priority('AI创业赚钱攻略'))