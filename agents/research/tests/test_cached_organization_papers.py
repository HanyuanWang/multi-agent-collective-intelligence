"""Version/date safety checks for local cached HTML parsing; no production writes."""
import copy
import hashlib
from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT),str(ROOT/'scripts')]
import ingest_cached_organization_papers as cached


def fixture(version='v2'):
    candidate={'id':'SYNTHETIC','candidate_key':'arxiv:2501.10001','title':'SYNTHETIC cached paper'}
    selected={'id':'SYNTHETIC-version','version_label':version,'metadata':{
      'arxiv_id':'2501.10001'+version,'arxiv_version':version,'first_submitted_at':'2026-10-15'}}
    state={'submission_date_status':'verified_v1_history','first_submitted_at':'2025-01-03',
       'submission_date_evidence':{'source_url':'https://example.org/SYNTHETIC','version':{'version':'v1','date':'2025-01-03'}}}
    html='<html><title>SYNTHETIC paper</title><article class="ltx_document"><p>arXiv:2501.10001'+version+'</p>'
    html+='<section class="ltx_section"><h2>Method</h2><p>'+('SYNTHETIC method with evidence from a complete paragraph. '*20)+'</p></section>'
    html+='<section class="ltx_section"><h2>Experiments</h2><p>'+('SYNTHETIC author-reported experiment, not an independent reproduction. '*20)+'</p></section></article></html>'
    raw=html.encode()
    source={'url':'https://arxiv.org/html/2501.10001'+version,'body':raw,'raw_sha256':hashlib.sha256(raw).hexdigest(),
       'raw_path':'SYNTHETIC/raw','fetched_at':'2026-11-03T01:00:00Z','cache_metadata_path':'SYNTHETIC/cache.json',
       'source_time_basis':'SYNTHETIC original source timestamp'}
    return candidate,selected,state,source


class CachedPaperTests(unittest.TestCase):
    def test_current_metadata_cannot_be_combined_with_old_fulltext(self):
        candidate,selected,state,source=fixture()
        selected['version_label']='v3';selected['metadata'].update(arxiv_version='v3',arxiv_id='2501.10001v3')
        with self.assertRaises(ValueError):cached.build_document(candidate,selected,state,source,'2501.10001')

    def test_actual_body_banner_must_match_versioned_response_url(self):
        candidate,selected,state,source=fixture()
        source['body']=source['body'].replace(b'arXiv:2501.10001v2',b'arXiv:2501.10001v1')
        with self.assertRaises(ValueError):cached.build_document(candidate,selected,state,source,'2501.10001')

    def test_verified_v1_date_is_preserved_separately_from_source_conflict(self):
        candidate,selected,state,source=fixture();before=copy.deepcopy(selected)
        doc,extracted=cached.build_document(candidate,selected,state,source,'2501.10001')
        self.assertEqual('2025-01-03',doc['metadata']['first_submitted_at'])
        self.assertEqual('2026-10-15',doc['metadata']['source_claimed_first_submitted_at'])
        self.assertEqual(state['submission_date_evidence'],doc['metadata']['first_submission_resolution']['evidence'])
        self.assertEqual(before,selected)
        self.assertEqual(source['fetched_at'],doc['fetched_at'])
        self.assertFalse(extracted['coverage']['deep_analysis_complete'])
        self.assertEqual('extractive_partial',extracted['analysis_status'])

    def test_unverified_revision_date_cannot_be_promoted_to_original_submission(self):
        candidate,selected,state,source=fixture();state['submission_date_status']='unverified_source_claim'
        with self.assertRaises(ValueError):cached.build_document(candidate,selected,state,source,'2501.10001')

    def test_an_abstract_page_is_not_fulltext_even_with_a_matching_id(self):
        candidate,selected,state,source=fixture()
        source['body']=b'<html><h1>SYNTHETIC abstract page</h1><p>arXiv:2501.10001v2</p><p>Abstract only</p></html>'
        with self.assertRaises(cached.acquisition.AcquisitionError):cached.build_document(candidate,selected,state,source,'2501.10001')
