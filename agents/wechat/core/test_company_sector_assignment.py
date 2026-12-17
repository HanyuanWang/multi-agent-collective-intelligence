import unittest
from wechat_company_sector import claims
from wechat_financing_rules import normalize

class SectorAssignmentTests(unittest.TestCase):
 def sectors(self,name,text):return {x['sector'] for x in claims(name,text)}
 def test_adjacent_headline_does_not_supply_company_sector(self):
  self.assertEqual(self.sectors('Instinct','中国AI大模型调用量连续二十二周领跑 AI初创公司Instinct完成融资。'),set())
 def test_coding_agent_is_developer_tool(self):
  self.assertEqual(self.sectors('Factory','企业级AI编程智能体公司Factory宣布融资。'),{'devtools'})
 def test_distinct_business_descriptions_still_conflict(self):
  self.assertEqual(self.sectors('示例科技','智能体公司示例科技。AI编程公司示例科技。'),{'agent','devtools'})
 def test_real_descriptor_after_financing_headline_is_preserved(self):
  self.assertEqual(self.sectors('示例科技','示例科技完成融资 具身智能基础设施供应商示例科技完成融资。'),{'embodied'})
 def test_training_data_is_infrastructure(self):
  self.assertEqual(self.sectors('示例科技','AI训练数据公司示例科技宣布融资。'),{'infrastructure'})
 def test_foundation_clause_then_explicit_chip_activity(self):
  self.assertEqual(self.sectors('示例科技','示例科技成立于2024年，注册地位于上海，专注大模型推理场景的AI芯片研发。'),{'infrastructure'})
 def test_plain_pharma_not_ai_science(self):
  self.assertEqual(self.sectors('示例生物','示例生物是一家创新生物医药企业。'),set())
 def test_physical_ai_is_embodied(self):
  self.assertEqual(self.sectors('示例科技','Physical AI初创公司示例科技完成融资。'),{'embodied'})
 def test_llm_development_platform_is_devtools(self):
  self.assertEqual(self.sectors('示例科技','示例科技是一套LLM应用开发与Agent工作流平台。'),{'devtools'})
 def test_direct_definition(self):
  self.assertEqual(self.sectors('示例科技','示例科技是一家机器人研发企业。'),{'embodied'})
 def test_customer_is_not_company_business(self):
  self.assertEqual(self.sectors('示例科技','示例科技的客户是一家机器人公司。'),set())
 def test_other_company_is_not_target(self):
  self.assertEqual(self.sectors('示例科技','机器人公司其他科技与示例科技合作。'),set())
 def test_chinese_name_prefix_is_not_identity(self):
  self.assertEqual(self.sectors('诺因','具身智能公司诺因智能完成融资。'),set())
 def test_announcement_after_english_name(self):
  self.assertEqual(self.sectors('Noeri','美国AI自进化创企Noeri官宣完成融资。'),{'agent'})
 def test_founding_clause(self):
  self.assertEqual(self.sectors('示例科技','示例科技成立于2025年，注册地位于上海，是一家专注于水下机器人研发与应用的高新技术企业。'),{'embodied'})
 def test_chip_is_infrastructure(self):
  self.assertEqual(self.sectors('示例科技','大模型芯片公司示例科技宣布融资。'),{'infrastructure'})
 def test_life_model_is_science(self):
  self.assertEqual(self.sectors('示例科技','示例科技致力于构建能够理解生命系统、预测干预响应的通用基础模型。'),{'science'})
 def test_generic_word_is_not_entity(self):
  self.assertEqual(self.sectors('披露','这家个人AI Agent公司披露完成融资。'),set())
 def test_future_plan_does_not_establish_business(self):
  self.assertEqual(self.sectors('示例科技','示例科技是未来计划转型的机器人公司。'),set())
 def test_conflicting_business_not_first_keyword(self):
  self.assertEqual(self.sectors('示例科技','机器人公司示例科技。大模型公司示例科技。'),{'embodied','models'})
 def test_negation(self):
  self.assertEqual(self.sectors('示例科技','这并非机器人公司示例科技，而是另一家公司。'),set())
 def test_future_financing_does_not_create_company(self):
  self.assertIsNone(normalize({'quote':'创始人告诉记者，很快会完成新一轮融资。','value':{}},'访谈','媒体'))
 def test_company_name_does_not_include_founding_age(self):
  self.assertIsNone(normalize({'quote':'示例科技成立仅六个月已完成多轮融资。','value':{}},'访谈','媒体'))
if __name__=='__main__':unittest.main()
