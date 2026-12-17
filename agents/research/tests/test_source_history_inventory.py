"""Synthetic fixtures; no claim of real historical source completeness."""
import copy,hashlib,sys,unittest,uuid
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from rt_agent import apple_publication_catalog as apple,history,monitor_store as ms,source_history_inventory as inv,store
from test_store import IsolatedPostgresTest


def source(category='09'):
    return {'source_id':'SYNTHETIC-source-'+uuid.uuid4().hex,'name':'SYNTHETIC Author',
      'original_url':'https://arxiv.org/search/?query=SYNTHETIC+Author&searchtype=all' if category=='09' else 'https://example.org/research/',
      'category':category+' SYNTHETIC','priority':'P0','owner_agent':'research-technology'}


def response(body):
    raw=body.encode();digest=hashlib.sha256(raw).hexdigest()
    return {'url':'https://example.org/research/','body':raw,'raw_sha256':digest,
      'raw_path':'SYNTHETIC/raw/'+digest,'fetched_at':'2026-11-04T00:00:00Z'}


class ParseTests(unittest.TestCase):
    def test_author_uses_full_frozen_period_without_lookback_or_category_restriction(self):
        scope=inv.author_scope(source(),'2024-11-03','2026-11-02')
        self.assertEqual('au:"SYNTHETIC Author"',scope['query'])
        self.assertEqual('2024-11-03',scope['start_date']);self.assertEqual('2026-11-02',scope['end_date'])
        self.assertNotIn('categories',scope);self.assertNotIn('lookback_hours',scope)
        self.assertFalse(scope['author_identity_verified'])

    def test_frontier_keeps_more_than_four_pages_and_all_arxiv_links(self):
        body='<main><h1>SYNTHETIC Research</h1><p>Official publication source fixture, no real work asserted.</p>'
        body+=''.join('<p><a href="/research/item-%d">SYNTHETIC publication %d</a></p>'%(n,n) for n in range(125))
        body+=''.join('<a href="https://arxiv.org/abs/2501.%05d">SYNTHETIC paper</a>'%n for n in range(1,18))
        body+='<a href="?page=2">Next</a></main>'
        parsed=inv.page_inventory(source('08'),response(body))
        self.assertEqual(126,len(parsed['frontier']));self.assertEqual(17,len(parsed['arxiv_references']))
        self.assertTrue(all(c['kind']=='official_page' for c in parsed['candidates']))
        self.assertFalse(parsed['coverage']['page_cap_applied'])
        self.assertIsNone(parsed['coverage']['source_total'])

    def test_navigation_challenge_and_cross_host_never_become_publications(self):
        with self.assertRaises(inv.acquisition.AcquisitionError):inv.page_inventory(source('08'),response('<title>Access denied</title>'))
        r=response('<main><h1>SYNTHETIC</h1><p>'+('Source text '*15)+'</p></main>');r['url']='https://other.example.org/research/'
        with self.assertRaises(inv.acquisition.AcquisitionError):inv.page_inventory(source('08'),r)
        body='<nav><a href="/research/navigation">Navigation item</a></nav><main><h1>SYNTHETIC</h1><p>'+('Source text '*15)+'</p><a href="https://github.com/login">Sign in</a></main>'
        parsed=inv.page_inventory(source('08'),response(body))
        self.assertFalse(parsed['candidates']);self.assertFalse(parsed['frontier'])


    def test_uri_encoding_preserves_query_and_rejects_controls_or_credentials(self):
        self.assertEqual('https://example.org/research/a%20b?q=%E6%A8%A1%E5%9E%8B&x=%2F',
          inv._url('https://example.org/research/a b?q=模型&x=%2F#fragment'))
        for url in ('https://example.org/a\nheader','https://user:secret@example.org/research/',
                    'file:///tmp/source','https://example.org:8443/research/','https://example.org/a\x7f'):
            with self.subTest(url=url):self.assertIsNone(inv._url(url))

    def test_native_exact_configured_root_redirect_is_saved_and_reused(self):
        body='<main><h1>SYNTHETIC Research</h1><p>'+('Official listing evidence '*8)+'</p><a href="/research/article">SYNTHETIC publication</a><a href="?page=2">Next</a></main>'
        original=source('08');r=response(body)
        r.update(original_url=original['original_url'],url='https://new.example.org/research/')
        parsed=inv.page_inventory(original,r);bridge=parsed['coverage']['verified_root_redirect']
        self.assertEqual(r['raw_sha256'],bridge['raw_sha256'])
        self.assertIn('https://new.example.org/research/?page=2',parsed['frontier'])
        next_response=response(body);next_response.update(original_url='https://new.example.org/research/?page=2',url='https://new.example.org/research/?page=2')
        continued=inv.page_inventory(dict(original,verified_root_redirects=[bridge]),next_response)
        self.assertIn('https://new.example.org/research/article',continued['frontier'])
        self.assertIsNone(continued['coverage']['verified_root_redirect'])

    def test_child_redirect_and_unproved_foreign_bridge_stay_rejected(self):
        body='<main><h1>SYNTHETIC Research</h1><p>'+('Official listing evidence '*8)+'</p></main>'
        original=source('08')
        for initial in (None,'https://example.org/research/child','https://foreign.example.org/research/'):
            r=response(body);r['url']='https://other.example.org/research/'
            if initial:r['original_url']=initial
            with self.subTest(initial=initial),self.assertRaises(inv.acquisition.AcquisitionError) as error:
                inv.page_inventory(original,r)
            self.assertEqual('source_host_changed',error.exception.code)
        forged={'original_url':original['original_url'],'final_url':'https://other.example.org/research/','raw_sha256':'not-a-digest','raw_path':'SYNTHETIC','fetched_at':'2026-11-04'}
        with self.assertRaises(inv.acquisition.AcquisitionError):inv.page_inventory(dict(original,verified_root_redirects=[forged]),r)


class SourceHistoryTests(IsolatedPostgresTest):
    def setUp(self):
        # Source IDs from prior fixtures remain inspectable but outside this seed.
        store.one("UPDATE source_registry SET config=config||'{\"owner_agent\":\"SYNTHETIC-prior-fixture\"}'::jsonb RETURNING id")

    def setup_source(self,category='09'):
        s=source(category)
        store.one('INSERT INTO source_registry(id,config,states) VALUES(%s,%s,%s) RETURNING id',(s['source_id'],Jsonb(s),Jsonb({'synthetic':True})))
        created=inv.seed();task=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(created[0]['task_id'],))
        return s,task

    def feed(self,ids,total,done=True,start=0,unparsed=None):
        return {'candidates':[{'url':'https://arxiv.org/abs/'+key+'v1','kind':'paper','title':'SYNTHETIC '+key,
          'metadata':{'canonical_arxiv_id':key,'arxiv_id':key+'v1','authors':[],'first_submitted_at':'2025-01-10'}} for key in ids],
          'cursor':{'start':start+len(ids)},'exhausted':done,'coverage':{'provider':'arxiv_api','endpoint':'https://export.arxiv.org/api/query?SYNTHETIC',
          'raw_sha256':hashlib.sha256(repr([ids,total,start]).encode()).hexdigest(),'raw_path':'SYNTHETIC/raw/feed.xml',
          'checked_at':'2026-11-04T00:00:00Z','total_reported':total,'unparsed_entries':unparsed or []}}

    def test_full_source_reference_commits_before_atomic_normalization_handoff(self):
        s,t=self.setup_source();ids=['2501.70001','2501.70002']
        before=store.one('SELECT count(*) n FROM research_candidates')['n']
        with patch.object(inv.arxiv_monitor,'discover',return_value=self.feed(ids,2)):
            result=inv.process(t)
        self.assertTrue(result['pagination_complete'])
        inventory=store.one('SELECT * FROM source_history_inventories WHERE task_id=%s',(t['id'],))
        self.assertEqual(ids,inventory['source_ids']);self.assertFalse(inventory['identity_verified'])
        self.assertEqual(before,store.one('SELECT count(*) n FROM research_candidates')['n'])
        page=store.one('SELECT * FROM source_history_pages WHERE inventory_id=%s',(inventory['id'],))
        self.assertEqual(ids,page['source_ids'])
        q=store.one("SELECT * FROM pipeline_queue WHERE kind='metadata_page' AND payload->>'job_id'=%s",(t['id'],))
        self.assertEqual(2,len(q['payload']['candidates']))
        with patch.object(inv.arxiv_monitor,'discover',side_effect=AssertionError('Completed reference must not refetch')):
            inv.process(t)
        self.assertEqual({'start':2},store.one('SELECT cursor FROM pipeline_queue WHERE id=%s',(t['id'],))['cursor'])

    def test_restart_paginates_all_records_and_preserves_first_page(self):
        _,t=self.setup_source()
        with patch.object(inv.arxiv_monitor,'discover',return_value=self.feed(['2501.70003'],2,False)):
            inv.process(t)
        t=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(t['id'],))
        with patch.object(inv.arxiv_monitor,'discover',return_value=self.feed(['2501.70004'],2,True,1)) as call:
            inv.process(t)
        self.assertEqual({'start':1},call.call_args.args[1])
        inventory=store.one('SELECT * FROM source_history_inventories WHERE task_id=%s',(t['id'],))
        self.assertEqual(['2501.70003','2501.70004'],inventory['source_ids'])
        self.assertEqual(2,store.one('SELECT count(*) n FROM source_history_pages WHERE inventory_id=%s',(inventory['id'],))['n'])

    def test_source_total_change_retains_old_pages_and_starts_new_reference(self):
        _,t=self.setup_source()
        with patch.object(inv.arxiv_monitor,'discover',return_value=self.feed(['2501.70005'],2,False)):
            inv.process(t)
        t=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(t['id'],))
        with patch.object(inv.arxiv_monitor,'discover',return_value=self.feed(['2501.70006'],3,True,1)):
            inv.process(t)
        inventory=store.one('SELECT * FROM source_history_inventories WHERE task_id=%s',(t['id'],))
        self.assertEqual(2,inventory['generation']);self.assertEqual([],inventory['source_ids'])
        self.assertFalse(inventory['pagination_complete']);self.assertIsNone(inventory['source_total'])
        self.assertEqual(2,store.one('SELECT count(*) n FROM source_history_pages WHERE inventory_id=%s',(inventory['id'],))['n'])
        self.assertEqual({},store.one('SELECT cursor FROM pipeline_queue WHERE id=%s',(t['id'],))['cursor'])

    def test_manual_pause_and_seed_replay_preserve_checkpoint(self):
        _,t=self.setup_source();original=copy.deepcopy(t['cursor'])
        store.one("UPDATE pipeline_queue SET state='paused' WHERE id=%s RETURNING id",(t['id'],))
        inv.seed()
        with patch.object(inv.arxiv_monitor,'discover',side_effect=AssertionError('Manual pause')):
            inv.process(t)
        saved=store.one('SELECT state,cursor FROM pipeline_queue WHERE id=%s',(t['id'],))
        self.assertEqual('paused',saved['state']);self.assertEqual(original,saved['cursor'])

    def test_unparsed_terminal_page_keeps_all_parsed_metadata_but_cannot_pass(self):
        _,t=self.setup_source()
        found=self.feed(['2501.70008','2501.70009'],3,True,unparsed=[{'synthetic':'unparsed-entry'}])
        with patch.object(inv.arxiv_monitor,'discover',return_value=found):result=inv.process(t)
        self.assertFalse(result['pagination_complete']);self.assertEqual('source_reference_incomplete',result['state'])
        inventory=store.one('SELECT * FROM source_history_inventories WHERE task_id=%s',(t['id'],))
        self.assertEqual(1,inventory['parse_failures']);self.assertEqual(3,inventory['source_total'])
        self.assertEqual(1,store.one('SELECT count(*) n FROM source_history_pages WHERE inventory_id=%s',(inventory['id'],))['n'])
        q=store.one("SELECT * FROM pipeline_queue WHERE kind='metadata_page' AND payload->>'job_id'=%s",(t['id'],))
        self.assertEqual(2,len(q['payload']['candidates']))
        self.assertEqual('needs_review',store.one('SELECT state FROM pipeline_queue WHERE id=%s',(t['id'],))['state'])

    def test_pause_during_changed_source_request_cannot_reset_reference_or_cursor(self):
        _,t=self.setup_source()
        with patch.object(inv.arxiv_monitor,'discover',return_value=self.feed(['2501.70010'],2,False)):
            inv.process(t)
        t=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(t['id'],))
        def pause_before_response(*args,**kwargs):
            store.one("UPDATE pipeline_queue SET state='paused' WHERE id=%s RETURNING id",(t['id'],))
            return self.feed(['2501.70011'],3,True,1)
        with patch.object(inv.arxiv_monitor,'discover',side_effect=pause_before_response):inv.process(t)
        inventory=store.one('SELECT * FROM source_history_inventories WHERE task_id=%s',(t['id'],))
        self.assertEqual(1,inventory['generation']);self.assertEqual(2,inventory['source_total'])
        self.assertEqual(['2501.70010'],inventory['source_ids'])
        q=store.one('SELECT state,cursor FROM pipeline_queue WHERE id=%s',(t['id'],))
        self.assertEqual('paused',q['state']);self.assertEqual({'start':1},q['cursor'])

    def test_html_frontier_exhaustion_does_not_invent_organization_denominator(self):
        _,t=self.setup_source('08')
        page=response('<main><h1>SYNTHETIC research listing</h1><p>'+('Text on the official source, '*10)+'</p><a href="https://arxiv.org/abs/2501.70007">SYNTHETIC official paper</a></main>')
        with patch.object(inv.acquisition,'fetch',return_value=page):result=inv.process(t)
        self.assertTrue(result['pagination_complete']);self.assertIsNone(result['source_total'])
        self.assertEqual('frontier_enumerated_organization_unverifiable',result['state'])
        self.assertEqual('completed_with_gaps',store.one('SELECT state FROM pipeline_queue WHERE id=%s',(t['id'],))['state'])


    def dead_link_task(self,tail=True):
        _,t=self.setup_source('08')
        html='<main><h1>SYNTHETIC official source</h1><p>'+('Primary source text '*10)+'</p><a href="/research/dead-link">SYNTHETIC dead link</a>'
        if tail:html+='<a href="/research/valid-link">SYNTHETIC valid link</a>'
        with patch.object(inv.acquisition,'fetch',return_value=response(html+'</main>')):inv.process(t)
        return store.one('SELECT * FROM pipeline_queue WHERE id=%s',(t['id'],))

    def test_dead_link_retains_original_error_and_resume_continues_without_false_completeness(self):
        t=self.dead_link_task();prior_error={'code':'http_404','attempt':5,'message':'SYNTHETIC original retained'}
        store.one('UPDATE pipeline_queue SET error=%s WHERE id=%s RETURNING id',(Jsonb(prior_error),t['id']))
        t=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(t['id'],))
        error=inv.acquisition.AcquisitionError('SYNTHETIC HTTP 404: '+t['cursor']['frontier'][0],code='http_404')
        with patch.object(inv.acquisition,'fetch',side_effect=error):result=inv.process(t)
        self.assertEqual('queued',result['task_state']);self.assertFalse(result['pagination_complete'])
        failure=store.one('SELECT * FROM source_history_failures WHERE task_id=%s',(t['id'],))
        self.assertEqual(t['cursor'],failure['request_cursor']);self.assertEqual(prior_error,failure['prior_queue_snapshot']['error'])
        self.assertEqual(t['payload'],failure['prior_queue_snapshot']['payload']);self.assertFalse(failure['evidence']['response_body_retained'])
        with patch.object(inv.acquisition,'fetch',side_effect=error),self.assertRaises(ValueError):inv.process(t)
        self.assertEqual(1,store.one('SELECT count(*) n FROM source_history_failures WHERE task_id=%s',(t['id'],))['n'])
        resumed=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(t['id'],))
        self.assertEqual(['https://example.org/research/valid-link'],resumed['cursor']['frontier'])
        valid=response('<main><h1>SYNTHETIC valid source</h1><p>'+('Source text '*15)+'</p></main>');valid['url']=resumed['cursor']['frontier'][0]
        with patch.object(inv.acquisition,'fetch',return_value=valid):final=inv.process(resumed)
        self.assertFalse(final['pagination_complete']);self.assertEqual('source_reference_incomplete',final['state'])
        inventory=store.one('SELECT * FROM source_history_inventories WHERE task_id=%s',(t['id'],))
        self.assertEqual(1,inventory['parse_failures']);self.assertFalse(inventory['pagination_complete'])
        saved=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(t['id'],))
        self.assertEqual('needs_review',saved['state']);self.assertEqual([failure['id']],saved['cursor']['failure_ids'])
        self.assertEqual(2,store.one('SELECT count(*) n FROM source_history_pages WHERE inventory_id=%s',(inventory['id'],))['n'])
        self.assertEqual(failure,store.one('SELECT * FROM source_history_failures WHERE id=%s',(failure['id'],)))
        with self.assertRaises(Exception):store.one('UPDATE source_history_failures SET error=%s WHERE id=%s RETURNING id',(Jsonb({'code':'http_410'}),failure['id']))

    def test_failure_transaction_interruption_rolls_back_then_restart_commits_once(self):
        from contextlib import contextmanager
        t=self.dead_link_task();original_connection=store.connection;error=inv.acquisition.AcquisitionError('SYNTHETIC gone',code='http_410')
        class InterruptAfterFailureInsert:
            def __init__(self,conn):self.conn=conn
            def execute(self,query,args=()):
                if query.startswith('UPDATE pipeline_queue SET state='):raise RuntimeError('SYNTHETIC process interruption before cursor advance')
                return self.conn.execute(query,args)
        @contextmanager
        def interrupted():
            with original_connection() as conn:yield InterruptAfterFailureInsert(conn)
        with patch.object(store,'connection',interrupted),patch.object(inv.acquisition,'fetch',side_effect=error),self.assertRaises(RuntimeError):inv.process(t)
        self.assertEqual(0,store.one('SELECT count(*) n FROM source_history_failures WHERE task_id=%s',(t['id'],))['n'])
        self.assertEqual(t['cursor'],store.one('SELECT cursor FROM pipeline_queue WHERE id=%s',(t['id'],))['cursor'])
        with patch.object(inv.acquisition,'fetch',side_effect=error):inv.process(store.one('SELECT * FROM pipeline_queue WHERE id=%s',(t['id'],)))
        self.assertEqual(1,store.one('SELECT count(*) n FROM source_history_failures WHERE task_id=%s',(t['id'],))['n'])

    def test_root_404_and_transient_or_access_failures_still_retry_without_advancement(self):
        _,root=self.setup_source('08')
        for code in ('http_404','http_410','rate_limited','dns_failed','network_error'):
            with self.subTest(root_error=code),patch.object(inv.acquisition,'fetch',side_effect=inv.acquisition.AcquisitionError('SYNTHETIC root '+code,code=code)),self.assertRaises(inv.acquisition.AcquisitionError):inv.process(root)
        self.assertEqual(root['cursor'],store.one('SELECT cursor FROM pipeline_queue WHERE id=%s',(root['id'],))['cursor'])
        page=response('<main><h1>SYNTHETIC official</h1><p>'+('Source text '*12)+'</p><a href="/research/child">SYNTHETIC child</a></main>')
        with patch.object(inv.acquisition,'fetch',return_value=page):inv.process(root)
        child=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(root['id'],))
        for code in ('rate_limited','dns_failed','network_error','request_deadline_exceeded'):
            with self.subTest(child_error=code),patch.object(inv.acquisition,'fetch',side_effect=inv.acquisition.AcquisitionError('SYNTHETIC child '+code,code=code)),self.assertRaises(inv.acquisition.AcquisitionError):inv.process(child)
        self.assertEqual(child['cursor'],store.one('SELECT cursor FROM pipeline_queue WHERE id=%s',(root['id'],))['cursor'])
        self.assertEqual(0,store.one('SELECT count(*) n FROM source_history_failures WHERE task_id=%s',(root['id'],))['n'])



    def test_deepmind_catalog_restart_keeps_all_source_IDs_and_normalizes_only_in_range_publications(self):
        from rt_agent import deepmind_publication_catalog as catalog,normalization
        from test_deepmind_publication_catalog import response as catalog_response
        config=dict(source('07'),source_id=catalog.SOURCE_ID,original_url='https://deepmind.google/blog/')
        store.one('INSERT INTO source_registry(id,config,states) VALUES(%s,%s,%s) RETURNING id',(catalog.SOURCE_ID,Jsonb(config),Jsonb({'synthetic':True})))
        task_id=catalog.seed();t=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task_id,))
        first=catalog_response([(1,'3 November 2024'),(2,'2 November 2026')])
        with patch.object(inv.acquisition,'fetch',return_value=first):inv.process(t)
        resumed=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task_id,))
        self.assertEqual(2,resumed['cursor']['page'])
        last=catalog_response([(3,'2 November 2024')],page=2)
        with patch.object(inv.acquisition,'fetch',return_value=last) as fetched:found=inv.process(resumed)
        self.assertEqual(catalog.endpoint(2),fetched.call_args.args[0]);self.assertTrue(found['pagination_complete'])
        inventory=store.one('SELECT * FROM source_history_inventories WHERE task_id=%s',(task_id,))
        self.assertEqual(3,inventory['source_total']);self.assertEqual(['deepmind:1','deepmind:2','deepmind:3'],inventory['source_ids'])
        children=store.rows("SELECT * FROM pipeline_queue WHERE role='normalization' AND payload->>'job_id'=%s",(task_id,))
        self.assertEqual(1,len(children));self.assertEqual(2,len(children[0]['payload']['candidates']))
        normalization.process(children[0])
        rows=store.rows("SELECT s.* FROM paper_index_state s JOIN research_candidates c ON c.id=s.candidate_id WHERE c.metadata->>'metadata_source'=%s",(catalog.VERSION,))
        self.assertEqual(2,len(rows));self.assertTrue(all(r['normalization_status']=='normalized' and r['target_membership']=='in_target' and r['submission_date_status']=='verified_official_publication' and r['first_submitted_at'] is None for r in rows))
        self.assertEqual(2,store.one('SELECT count(*) n FROM source_history_pages WHERE inventory_id=%s',(inventory['id'],))['n'])


    def test_apple_catalog_promotes_exact_paper_type_with_prior_classification_evidence(self):
        from test_apple_publication_catalog import post,response as apple_response
        source_config=dict(source('07'),source_id=apple.SOURCE_ID,original_url='https://machinelearning.apple.com/')
        store.one('INSERT INTO source_registry(id,config,states) VALUES(%s,%s,%s) RETURNING id',
          (apple.SOURCE_ID,Jsonb(source_config),Jsonb({'synthetic':True})))
        legacy={'url':apple.URL+'synthetic-paper-1','kind':'official_page','title':'SYNTHETIC legacy link','metadata':{'synthetic':True}}
        job=store.create_job('backfill',{'provider':'synthetic'},{'max_items':50,'max_seconds':30})
        old=ms.save_page(job,{'candidates':[legacy],'coverage':{'synthetic':True}})[0]
        old_version=store.one('SELECT * FROM candidate_versions WHERE id=%s',(old['version_id'],))
        task_id=apple.seed();task=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task_id,))
        with patch.object(inv.acquisition,'fetch',return_value=apple_response([post(1)])):
            found=inv.process(task)
        self.assertEqual('official_catalog_enumerated',found['state']);self.assertEqual(1,found['source_total'])
        saved=store.one('SELECT * FROM research_candidates WHERE id=%s',(old['candidate_id'],))
        self.assertEqual('paper',saved['kind']);self.assertEqual(old['version_id'],saved['current_metadata_version'])
        self.assertEqual(old_version,store.one('SELECT * FROM candidate_versions WHERE id=%s',(old['version_id'],)))
        proof=store.one('SELECT coverage FROM source_history_pages WHERE inventory_id=(SELECT id FROM source_history_inventories WHERE task_id=%s)',(task_id,))['coverage']
        self.assertEqual('official_page',proof['prior_candidate_classifications'][0]['kind'])
        self.assertEqual(old['candidate_id'],proof['prior_candidate_classifications'][0]['id'])


if __name__=='__main__':unittest.main()
