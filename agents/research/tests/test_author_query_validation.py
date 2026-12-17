# Synthetic evidence guards; no claim of real author identity.
import copy,hashlib,sys,tempfile,unittest
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from rt_agent import arxiv_monitor,author_query_validation as v


class ExactAuthorQueryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.scope={'provider':'arxiv_api','query':'au:"SYNTHETIC Author"','start_date':'2024-11-03','end_date':'2026-11-02','sort_by':'submittedDate','sort_order':'ascending'}
        self.raw=b"<feed xmlns='http://www.w3.org/2005/Atom' xmlns:opensearch='http://a9.com/-/spec/opensearch/1.1/'><id>SYNTHETIC</id><title>SYNTHETIC</title><updated>2026-11-04T00:00:00Z</updated><opensearch:totalResults>1</opensearch:totalResults><entry><id>http://arxiv.org/abs/2501.12345v1</id><title>SYNTHETIC</title><summary>Synthetic evidence only</summary><published>2025-01-10T00:00:00Z</published><updated>2025-01-10T00:00:00Z</updated><author><name>SYNTHETIC Author</name></author></entry></feed>"
        self.path=Path(self.temp.name)/'SYNTHETIC.xml';self.path.write_bytes(self.raw)
        self.url='https://export.arxiv.org/api/query?'+urlencode({'search_query':arxiv_monitor.build_query(self.scope),'start':0,'sortBy':'submittedDate','sortOrder':'ascending'})
        self.inventory={'scope':self.scope,'source_total':1,'source_ids':['2501.12345'],'pagination_complete':True,'parse_failures':0,'target_start':'2024-11-03','target_end':'2026-11-02'}
        self.task={'state':'completed'};self.digest=hashlib.sha256(self.raw).hexdigest()
        self.pages=[{'id':'SYNTHETIC-page','raw_path':str(self.path),'raw_sha256':self.digest,'source_url':self.url,'source_total':1,'source_ids':['2501.12345'],'parse_failures':[],
          'coverage':{'page_start':0,'checked_at':'2026-11-04T00:00:00Z'}}]
        candidates=arxiv_monitor.parse_feed(self.raw,source_url=self.url,is_rss=False,matching_scope=self.scope)['candidates']
        self.children=[{'state':'completed','payload':{'coverage':{'raw_sha256':self.digest},'candidates':candidates}}]
        self.rows=[{'candidate_key':'arxiv:2501.12345','kind':'paper','normalization_status':'normalized','first_submitted_at':'2025-01-10T00:00:00+00:00','target_membership':'in_target'}]

    def verify(self):
        with patch.object(v.acquisition,'allowed_raw_path',return_value=True):return v.validate(self.inventory,self.task,self.pages,self.children,self.rows)

    def test_complete_primary_query_preserves_unverified_identity_boundary(self):
        result=self.verify();self.assertTrue(result['ready']);proof=result['exact_query_coverage']
        self.assertFalse(proof['author_identity_verified']);self.assertFalse(proof['all_person_works_verified'])
        self.assertEqual(1,proof['source_total']);self.assertEqual(self.digest,proof['source_evidence'][0]['raw_sha256'])

    def test_different_query_or_noncontiguous_offset_never_passes(self):
        self.pages[0]['source_url']=self.url.replace('start=0','start=10')
        self.assertFalse(self.verify()['ready'])
        self.pages[0]['source_url']=self.url.replace('SYNTHETIC','DIFFERENT')
        self.assertFalse(self.verify()['ready'])

    def test_replaced_raw_body_or_outside_allowed_root_raises(self):
        self.path.write_bytes(self.raw+b'changed')
        with self.assertRaises(ValueError):self.verify()
        self.path.write_bytes(self.raw)
        with patch.object(v.acquisition,'allowed_raw_path',return_value=False),self.assertRaises(ValueError):
            v.validate(self.inventory,self.task,self.pages,self.children,self.rows)

    def test_missing_normalization_or_wrong_date_never_passes(self):
        self.children[0]['state']='queued';self.assertFalse(self.verify()['ready'])
        self.children[0]['state']='completed';self.rows[0]['first_submitted_at']='2025-01-11T00:00:00Z';self.assertFalse(self.verify()['ready'])

    def test_mismatched_ledger_denominator_and_payload_never_passes(self):
        self.inventory['source_total']=2;self.assertFalse(self.verify()['ready'])
        self.inventory['source_total']=1;self.pages[0]['source_ids']=['2501.99999'];self.assertFalse(self.verify()['ready'])
        self.pages[0]['source_ids']=['2501.12345'];self.children[0]['payload']['candidates']=[];self.assertFalse(self.verify()['ready'])


if __name__=='__main__':unittest.main()
