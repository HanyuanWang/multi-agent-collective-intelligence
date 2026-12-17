import unittest,tempfile
from pathlib import Path
import agent,pipeline
class EvidenceTests(unittest.TestCase):
 def test_status_and_positions(self):
  p={'body':'甲公司正在融资。我认为机器人值得关注。乙公司尚未完成融资。','images':[{'ocr_text':'丙公司完成1000万元融资。'}]}
  c=pipeline.extract(p)
  self.assertEqual([x['assertion_status'] for x in c],['fundraising','opinion','negated_or_disputed','completion_claim'])
  self.assertEqual(c[-1]['locator'],'image:0')
 def test_transaction_and_duplicate(self):
  old=agent.DB
  with tempfile.TemporaryDirectory() as d:
   agent.DB=Path(d)/'test.sqlite3'
   p={'note_id':'unit-only','original_url':'https://example.invalid','source':'unit-test','rights':'authorized_local_storage','body':'测试证据。','claims':[{'kind':'company_candidate','quote':'不存在','locator':'body'}]}
   with self.assertRaises(ValueError):agent.intake(p)
   self.assertEqual(len(agent.snapshot()['notes']),0)
   p['claims']=[];self.assertEqual(agent.intake(dict(p))['status'],'stored');self.assertEqual(agent.intake(dict(p))['status'],'duplicate')
  agent.DB=old
if __name__=='__main__':unittest.main()
