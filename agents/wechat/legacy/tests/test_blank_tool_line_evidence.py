import sys,unittest,json,hashlib
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_research_quality as rq
class BlankToolLineEvidenceTests(unittest.TestCase):
 def proof(self,quote):
  text='Fixture (https://example.org/article)\n【test-view】 [wordlim: 200] Content type: text/html; Source: open({"ref_id":"https://example.org/article"}); Total lines: 3\nL0: Product identity\nL1: \nL2: 0'
  raw=json.dumps({'content':[{'type':'text','text':text}]}).encode()
  s={'url':'https://example.org/article','method':'web_tool','access_status':'READ','tool_reference':'test-view','raw_path':str(ROOT/'acceptance/unit-only.json'),'raw_sha256':hashlib.sha256(raw).hexdigest(),'text':text}
  with patch.object(Path,'read_bytes',return_value=raw):
   return rq._source_proof(s,{'quote':quote,'relation':'CONTEXT','reason':'Isolated test of preserving substantive zero versus a blank source line.'})
 def test_blank_line_prefix_rejected(self):
  with self.assertRaisesRegex(ValueError,'blank tool line'):self.proof('L1: ')
 def test_substantive_zero_is_not_blank(self):
  self.assertTrue(self.proof('L2: 0'))
if __name__=='__main__':unittest.main()
