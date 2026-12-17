"""Synthetic frontier/identity fixtures; actual official-source evidence separate."""
import copy
import hashlib
from pathlib import Path
import sys
import unittest
import uuid
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from rt_agent import history,official_inventory as inventory,research_search,store
from test_store import IsolatedPostgresTest


def org():
    quote='SYNTHETIC Research Lab is also named SYNTHETIC Lab.'
    proof={'source_url':'https://example.org/','quote':quote,'source_version':'SYNTHETIC-v1'}
    return {'id':'SYNTHETIC-org:'+uuid.uuid4().hex,'name':'SYNTHETIC Research Lab','website':'https://example.org/',
        'inventory_urls':['https://example.org/research/'],'output_url_prefixes':['https://example.org/research/'],
        'interval_seconds':86400,'aliases':[{'name':'SYNTHETIC Research Lab','evidence':proof},{'name':'SYNTHETIC Lab','evidence':proof}],
        'outputs':[]}


def response(url,body):
    raw=body.encode('utf-8')
    return {'url':url,'body':raw,'raw_sha256':hashlib.sha256(raw).hexdigest(),'raw_path':'SYNTHETIC/raw/'+hashlib.sha256(raw).hexdigest(),
            'fetched_at':'2026-11-03T00:00:00Z'}


class InventoryParseTests(unittest.TestCase):
    def test_access_challenge_is_not_a_successful_empty_inventory(self):
        with self.assertRaises(inventory.acquisition.AcquisitionError):
            inventory.parse_page(org(),response('https://example.org/research/','<title>Just a moment</title><h1>Research</h1>'))

    def test_all_explicit_links_and_frontier_kept_without_top_three(self):
        organization=org()
        body='<h1>Research</h1>'+''.join('<p><a href="https://arxiv.org/abs/2501.%05dv1">SYNTHETIC paper</a></p>'%n for n in range(1,124))
        body+=''.join('<a href="/research/item-%d/">SYNTHETIC project</a>'%n for n in range(150))
        found=inventory.parse_page(organization,response('https://example.org/research/',body))
        self.assertEqual(123,len(found['references']))
        self.assertEqual(150,len(found['frontier']))
        self.assertFalse(found['previews'])

    def test_exact_paper_affiliation_does_not_associate_its_citations(self):
        organization=org()
        body='<h1>SYNTHETIC paper</h1><div class="ltx_authors">Author A, SYNTHETIC Research Lab</div><p>Abstract</p><a href="https://arxiv.org/abs/2401.10001">Cited unrelated work</a>'
        found=inventory.parse_page(organization,response('https://arxiv.org/html/2501.10001v1',body))
        self.assertEqual(['2501.10001'],[r['arxiv_id'] for r in found['references']])
        self.assertEqual('paper_affiliation',found['references'][0]['relation_type'])
        self.assertFalse(found['frontier'])

    def test_org_in_body_does_not_prove_author_affiliation(self):
        organization=org()
        body='<h1>SYNTHETIC paper</h1><div class="ltx_authors">Other Lab</div><p>Abstract</p><p>We compare SYNTHETIC Research Lab work</p>'
        self.assertFalse(inventory.parse_page(organization,response('https://arxiv.org/html/2501.10001v1',body))['references'])

    def test_preview_is_output_and_month_never_becomes_submission_day(self):
        organization=org();url='https://example.org/research/preview/'
        organization['outputs']=[{'source_url':url,'publication_date':'2026-07','date_precision':'month','date_evidence_quote':'July 2026 Research preview'}]
        found=inventory.parse_page(organization,response(url,'<h1>SYNTHETIC Preview</h1><p>July 2026 Research preview</p>'))
        candidate=found['previews'][0];meta=candidate['metadata']
        self.assertEqual('research_output',candidate['kind'])
        self.assertEqual('2026-07',meta['publication_date'])
        self.assertEqual('month',meta['publication_date_precision'])
        self.assertIsNone(meta['first_submitted_at'])
        self.assertEqual('research_preview',meta['publication_status'])
        self.assertFalse(meta['fulltext_analyzed'])

    def test_config_date_without_actual_quote_is_not_used(self):
        organization=org();url='https://example.org/research/preview/'
        organization['outputs']=[{'source_url':url,'publication_date':'2026-07-01','date_precision':'day','date_evidence_quote':'Not in fetched document'}]
        meta=inventory.parse_page(organization,response(url,'<h1>SYNTHETIC Preview</h1>'))['previews'][0]['metadata']
        self.assertIsNone(meta['publication_date'])

    def test_foreign_company_domain_not_accepted_as_official_listing(self):
        with self.assertRaises(ValueError):
            inventory.parse_page(org(),response('https://other.example.org/research/','<h1>SYNTHETIC</h1>'))


class InventoryPersistenceTests(IsolatedPostgresTest):
    def task(self,kind,payload):
        with store.connection() as conn:
            task_id=history.enqueue(conn,'linking' if kind.endswith('associate') else 'historical',kind,'SYNTHETIC:'+uuid.uuid4().hex,payload)
        return store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task_id,))

    def test_page_replay_deduplicates_fetch_and_association_without_metadata_overwrite(self):
        organization=org();url='https://example.org/research/'
        task=self.task('official_inventory',{'organization_id':organization['id']})
        page=response(url,'<h1>Research</h1><p><a href="https://arxiv.org/abs/2501.10001v1">SYNTHETIC paper</a></p>')
        with patch.object(inventory,'organization',return_value=organization),patch.object(inventory.acquisition,'fetch',return_value=page):
            inventory.process(task)
            page['fetched_at']='2026-11-03T01:00:00Z'
            inventory.process(task)
        fetch=store.rows("SELECT * FROM pipeline_queue WHERE kind='official_inventory_fetch' AND payload->>'organization_id'=%s",(organization['id'],))
        association=store.rows("SELECT * FROM pipeline_queue WHERE kind='official_inventory_associate' AND payload->>'organization_id'=%s",(organization['id'],))
        self.assertEqual(1,len(fetch));self.assertEqual(1,len(association))
        self.assertEqual(0,store.one("SELECT count(*) n FROM research_candidates WHERE candidate_key='arxiv:2501.10001'")['n'])
        current=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],))
        self.assertEqual('queued',current['state'])
        self.assertTrue(current['cursor']['last_success_at'])
        self.assertGreaterEqual((current['next_run_at']-current['created_at']).total_seconds(),86399)

    def test_research_preview_saved_and_evidenced_but_never_counted_as_paper(self):
        organization=org();url='https://example.org/research/preview/'
        organization['inventory_urls']=[url+'/index']
        organization['outputs']=[{'source_url':url,'publication_date':'2026-07','date_precision':'month','date_evidence_quote':'July 2026 Research preview'}]
        task=self.task('official_inventory',{'organization_id':organization['id']})
        task['cursor']={'frontier':[url],'visited':[]}
        page=response(url,'<h1>SYNTHETIC Preview</h1><p>July 2026 Research preview</p>')
        with patch.object(inventory,'organization',return_value=organization),patch.object(inventory.acquisition,'fetch',return_value=page):
            inventory.process(task)
        row=store.one('SELECT * FROM research_candidates WHERE canonical_url=%s',(url,))
        self.assertEqual('research_output',row['kind'])
        self.assertIsNone(row['metadata']['first_submitted_at'])
        relations=store.rows('SELECT * FROM research_entity_evidence WHERE candidate_id=%s',(row['id'],))
        self.assertEqual(1,len(relations))
        self.assertEqual(url,relations[0]['evidence']['target_url'])

    def test_association_waits_for_exact_metadata_without_fabricated_paper(self):
        task=self.task('official_inventory_associate',{'arxiv_id':'2501.99999','organization_id':'SYNTHETIC','entity_id':'SYNTHETIC'})
        inventory.process(task)
        current=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],))
        self.assertEqual('retry_wait',current['state'])
        self.assertEqual('awaiting_exact_metadata',current['error']['code'])
        self.assertIsNone(store.one("SELECT * FROM research_candidates WHERE candidate_key='arxiv:2501.99999'"))

    def test_exact_metadata_handoff_is_persisted_before_completion(self):
        organization=org();task=self.task('official_inventory_fetch',{'organization_id':organization['id'],'arxiv_id':'2501.10002'})
        found={'candidates':[{'kind':'paper','url':'https://arxiv.org/abs/2501.10002v1','title':'SYNTHETIC','metadata':{'arxiv_id':'2501.10002v1'}}],
               'cursor':{'done':True},'exhausted':True,'coverage':{'synthetic':True}}
        with patch.object(inventory,'organization',return_value=organization),patch.object(inventory.arxiv_monitor,'discover',return_value=found):
            inventory.process(task)
        current=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],))
        self.assertEqual('completed',current['state'])
        metadata=store.rows("SELECT * FROM pipeline_queue WHERE role='normalization' AND payload->>'job_id'=%s",(task['id'],))
        self.assertEqual(1,len(metadata))
        self.assertEqual(found['candidates'],metadata[0]['payload']['candidates'])
