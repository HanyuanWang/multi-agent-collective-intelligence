import unittest
from deal_sourcing.resolutions import validate_identity_side
class IdentityBridgeTests(unittest.TestCase):
 def test_different_events_have_different_anchors(self):
  src='星云科技成立于2020年，创始人张某，开发GPU。2025年融资，机构甲领投。'
  validate_identity_side('星云科技','星云科技2020年由张某成立',src,['2020','张某'])
  validate_identity_side('星云科技','星云科技2025年机构甲领投',src,['2025','机构甲'])
 def test_name_only_rejected(self):
  with self.assertRaises(ValueError):validate_identity_side('星云科技','星云科技融资','星云科技融资',['星云科技','融资'])
 def test_missing_anchor_rejected(self):
  with self.assertRaises(ValueError):validate_identity_side('星云科技','星云科技2020年GPU','星云科技2021年GPU',['2020','GPU'])
 def test_other_company_rejected(self):
  with self.assertRaises(ValueError):validate_identity_side('星云科技','星云科技2020年GPU','其他公司2020年GPU',['2020','GPU'])
 def test_duplicate_anchor_rejected(self):
  with self.assertRaises(ValueError):validate_identity_side('星云科技','星云科技2020年GPU','星云科技2020年GPU',['GPU','GPU'])
if __name__=='__main__':unittest.main()
