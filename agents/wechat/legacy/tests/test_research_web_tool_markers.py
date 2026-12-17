"""Web read-proof formats; isolated files only, no database or network calls."""
import hashlib,json,re,unittest,uuid
from pathlib import Path
import wi_research_quality as quality
ROOT=Path(quality.ROOT)
OUT=ROOT/'acceptance/reference-verification-20261110/web-marker-tests'

class SourceMarkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):OUT.mkdir(parents=True,exist_ok=True)
    def make(self,marker,metadata='Content type: text/html; Source: open({}); Total lines: 2',actual_url='https://proof.example.test/report',envelope=True):
        quote='This isolated fixture describes the measured experimental result with complete source context.'
        page='Synthetic source ('+actual_url+')\n'+marker+' '+metadata+'\nL0: '+quote+'\nL1: End.'
        payload={'isolated_test_fixture':True,'content':page} if envelope else page
        path=OUT/(uuid.uuid4().hex+'.json');path.write_text(json.dumps(payload,ensure_ascii=False),encoding='utf-8')
        source={'url':'https://proof.example.test/report','source_type':'original_paper','method':'web_tool','access_status':'READ','http_status':None,'tool_reference':'turn123view0','raw_path':str(path),'raw_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'text':quote}
        evidence={'quote':quote,'relation':'SUPPORTS','reason':'Boundary fixture only; no production assertion.'}
        return source,evidence
    def test_legacy_marker_valid(self):
        source,evidence=self.make('【turn123view0】');self.assertEqual(quality._source_proof(source,evidence)['text'],evidence['quote'])
    def test_current_marker_valid(self):
        source,evidence=self.make('\ue200cite\ue202turn123view0\ue201',envelope=False);self.assertEqual(quality._source_proof(source,evidence)['text'],evidence['quote'])
    def test_search_snippet_rejected(self):
        for marker in ('【turn123view0】','\ue200cite\ue202turn123view0\ue201'):
            source,evidence=self.make(marker,metadata='Source: search_query({}); Total lines: 2')
            with self.subTest(marker=marker),self.assertRaises(ValueError):quality._source_proof(source,evidence)
    def test_wrong_url_rejected(self):
        source,evidence=self.make('\ue200cite\ue202turn123view0\ue201',actual_url='https://different.example.test/report')
        with self.assertRaises(ValueError):quality._source_proof(source,evidence)
    def test_wrong_or_partial_reference_rejected(self):
        for marker in ('\ue200cite\ue202turn123view01\ue201','【turn123view01】'):
            source,evidence=self.make(marker)
            with self.subTest(marker=marker),self.assertRaises(ValueError):quality._source_proof(source,evidence)
    def test_raw_hash_mismatch_rejected(self):
        source,evidence=self.make('\ue200cite\ue202turn123view0\ue201');source['raw_sha256']='0'*64
        with self.assertRaises(ValueError):quality._source_proof(source,evidence)
    def test_quote_absent_rejected(self):
        source,evidence=self.make('\ue200cite\ue202turn123view0\ue201');evidence['quote']='A different conclusion.'
        with self.assertRaises(ValueError):quality._source_proof(source,evidence)
    def test_find_without_page_metadata_rejected(self):
        source,evidence=self.make('\ue200cite\ue202turn123view0\ue201',metadata='Source: find({})')
        with self.assertRaises(ValueError):quality._source_proof(source,evidence)
    def test_http_error_or_tool_failure_rejected(self):
        source,evidence=self.make('\ue200cite\ue202turn123view0\ue201');source['http_status']=403
        with self.assertRaises(ValueError):quality._source_proof(source,evidence)

if __name__=='__main__':unittest.main()
