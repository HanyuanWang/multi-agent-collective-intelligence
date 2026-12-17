"""Readable DOM listings and offline CAS upgrades, using isolated real PG."""
import copy,hashlib,sys,unittest,uuid
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from rt_agent import acquisition,fulltext_reparse as reparse,history,store
from test_store import IsolatedPostgresTest,synthetic_document,synthetic_extraction


def html_fixture(extra=''):
    return ('<html><title>SYNTHETIC offline source</title><article class="ltx_document"><h1>SYNTHETIC title</h1>'
      '<section id="S1"><h2>Method</h2><p>'+('SYNTHETIC source evidence; no real scientific experiment. '*5)+'</p>'
      '<div class="ltx_listing" id="code.1"><div class="ltx_listingline">raise RuntimeError("SYNTHETIC MUST NEVER RUN")</div>'
      '<div class="ltx_listingline">second_line = 2</div></div>'+extra+'</section></article></html>').encode()


class DOMListingTests(unittest.TestCase):
    def test_dom_code_and_prompt_readable_with_lines_without_execution(self):
        result=acquisition.parse_html(html_fixture(), 'https://arxiv.org/html/9912.00001v1',paper=True)
        listing=[x for x in result['sections'] if x['locator'].get('type')=='html_code_listing']
        self.assertEqual(1,len(listing));self.assertIn('raise RuntimeError("SYNTHETIC MUST NEVER RUN")\nsecond_line = 2',listing[0]['text'])
        self.assertEqual('code.1',listing[0]['locator']['element_id']);self.assertEqual(2,listing[0]['locator']['line_count'])
        self.assertIn('not executed',listing[0]['locator']['extraction']);self.assertEqual(1,result['coverage']['code_listings_parsed'])
    def test_listing_inside_pre_or_table_is_not_appended_twice(self):
        extra='<pre><div class="ltx_listing" id="insidepre">SYNTHETIC_PRE_SENTINEL</div></pre><table><tr><td><div class="ltx_listing" id="insidetable">SYNTHETIC_TABLE_SENTINEL</div></td></tr></table>'
        result=acquisition.parse_html(html_fixture(extra),'https://arxiv.org/html/9912.00001v1',paper=True)
        all_text='\n'.join(x['text'] for x in result['sections'])
        self.assertEqual(1,all_text.count('SYNTHETIC_PRE_SENTINEL'));self.assertEqual(1,all_text.count('SYNTHETIC_TABLE_SENTINEL'))
        self.assertEqual(1,result['coverage']['code_listings_parsed'])
        self.assertEqual(['code.1'],[x['locator']['element_id'] for x in result['sections'] if x['locator'].get('type')=='html_code_listing'])
    def test_unreadable_listing_is_explicit_coverage_gap(self):
        extra='<div class="ltx_listing" id="empty"><div class="ltx_listing_data"></div></div>'
        result=acquisition.parse_html(html_fixture(extra),'https://arxiv.org/html/9912.00001v1',paper=True)
        self.assertEqual(['empty'],result['coverage']['unreadable_code_listings']);self.assertEqual(1,result['coverage']['code_listings_parsed'])


class OfflineReparseTests(IsolatedPostgresTest):
    def source(self,changed_prefix=False,raw=None):
        raw=html_fixture() if raw is None else raw;path=acquisition.raw_dir()/('SYNTHETIC-offline-reparse-'+uuid.uuid4().hex+'.html')
        with path.open('xb') as f:f.write(raw)
        parsed=acquisition.parse_html(raw,'https://arxiv.org/html/9912.00001v1',paper=True)
        legacy=[copy.deepcopy(s) for s in parsed['sections'] if s['locator'].get('type')!='html_code_listing']
        if changed_prefix:legacy[0]['text']+=' SYNTHETIC historical parser difference'
        doc=synthetic_document('synthetic:offline-reparse:'+uuid.uuid4().hex)
        doc.update(source_url='https://arxiv.org/html/9912.00001v1',raw_path=str(path),raw_sha256=hashlib.sha256(raw).hexdigest(),
          content_status='fulltext_acquired',sections=legacy,coverage={'format':'html','truncated':False},
          fetched_at='2025-12-01T01:02:03Z',extractor_version='SYNTHETIC-legacy-sections')
        extracted=synthetic_extraction(doc);extracted['analysis_status']='SYNTHETIC_previously_reviewed';extracted['coverage']={'deep_analysis_complete':True,'synthetic':True}
        saved=store.ingest(doc,extracted,self.new_job()['id'])
        return {'saved':saved,'doc':doc,'path':path,'raw':raw,'original':store.one('SELECT * FROM artifact_versions WHERE id=%s',(saved['version_id'],)),
          'evidence':store.rows('SELECT * FROM evidence WHERE version_id=%s ORDER BY id',(saved['version_id'],))}
    def task(self,sources):
        with store.connection() as conn:
            tid=history.enqueue(conn,'historical',reparse.KIND,'SYNTHETIC-reparse:'+uuid.uuid4().hex,{'source_version_ids':[x['saved']['version_id'] for x in sources]})
        return store.one('SELECT * FROM pipeline_queue WHERE id=%s',(tid,))
    def current(self,source):return store.one('SELECT * FROM research_artifacts WHERE id=%s',(source['saved']['artifact_id'],))
    def unchanged_original(self,source):
        self.assertEqual(source['original'],store.one('SELECT * FROM artifact_versions WHERE id=%s',(source['saved']['version_id'],)))
        self.assertEqual(source['evidence'],store.rows('SELECT * FROM evidence WHERE version_id=%s ORDER BY id',(source['saved']['version_id'],)))
    def test_upgrade_retains_original_evidence_prefix_and_acquisition_time(self):
        source=self.source();task=self.task([source])
        with patch.object(acquisition,'fetch',side_effect=AssertionError('offline upgrade must not fetch')):
            result=reparse.process(task)
        self.assertEqual('parsed_source_upgraded',result['status']);self.unchanged_original(source)
        current=self.current(source);new=store.one('SELECT * FROM artifact_versions WHERE id=%s',(current['current_version'],))
        self.assertNotEqual(source['saved']['version_id'],new['id']);self.assertEqual(source['original']['raw_sha256'],new['raw_sha256'])
        self.assertEqual(source['doc']['sections'],new['document']['sections'][:len(source['doc']['sections'])])
        self.assertEqual(source['doc']['fetched_at'],new['document']['fetched_at']);self.assertFalse(new['extraction']['coverage']['deep_analysis_complete'])
        self.assertEqual('needs_review_added_source_text',new['extraction']['analysis_status'])
        self.assertFalse(new['document']['parse_upgrade']['code_executed'])
        self.assertEqual('completed',store.one('SELECT state FROM pipeline_queue WHERE id=%s',(task['id'],))['state'])
        children=store.rows("SELECT kind,payload FROM pipeline_queue WHERE payload->>'version_id'=%s OR payload->>'source_version_id'=%s",(new['id'],new['id']))
        self.assertEqual({'technical_analysis','link_artifact'},{x['kind'] for x in children})
    def test_interruption_between_items_resumes_only_remaining_source(self):
        first=self.source();second=self.source();task=self.task([first,second]);reparse.process(task)
        saved=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],));self.assertEqual(1,saved['cursor']['offset'])
        with patch.object(acquisition,'parse_html',side_effect=RuntimeError('SYNTHETIC process interruption')):
            with self.assertRaisesRegex(RuntimeError,'interruption'):reparse.process(saved)
        self.assertEqual(saved['cursor'],store.one('SELECT cursor FROM pipeline_queue WHERE id=%s',(task['id'],))['cursor'])
        self.assertEqual(second['saved']['version_id'],self.current(second)['current_version'])
        reparse.process(store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],)))
        done=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],));self.assertEqual('completed',done['state']);self.assertEqual(2,done['cursor']['offset'])
        reparse.process(done)
        self.assertEqual(2,store.one('SELECT count(*) n FROM artifact_versions WHERE artifact_id=%s',(first['saved']['artifact_id'],))['n'])
        self.unchanged_original(first);self.unchanged_original(second)
    def test_ingest_failure_rolls_back_cursor_version_and_new_jobs(self):
        source=self.source();task=self.task([source]);before=store.one('SELECT count(*) n FROM artifact_versions')['n']
        with patch.object(store,'ingest',side_effect=RuntimeError('SYNTHETIC interrupted transaction')):
            with self.assertRaisesRegex(RuntimeError,'interrupted'):reparse.process(task)
        self.assertEqual(before,store.one('SELECT count(*) n FROM artifact_versions')['n']);self.assertEqual({},store.one('SELECT cursor FROM pipeline_queue WHERE id=%s',(task['id'],))['cursor'])
        self.assertIsNone(store.job(task['id']));self.unchanged_original(source)
        self.assertEqual('parsed_source_upgraded',reparse.process(store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],)))['status'])
    def test_concurrently_new_source_is_not_overwritten(self):
        source=self.source();task=self.task([source]);original_parse=acquisition.parse_html;new_saved={}
        def update_source(*args,**kwargs):
            parsed=original_parse(*args,**kwargs);newdoc=copy.deepcopy(source['doc']);newdoc['version']='v2';newdoc['extractor_version']='SYNTHETIC-concurrent-source'
            new_saved.update(store.ingest(newdoc,synthetic_extraction(newdoc),self.new_job()['id']));return parsed
        with patch.object(acquisition,'parse_html',side_effect=update_source):result=reparse.process(task)
        self.assertEqual('superseded_source_preserved',result['status']);self.assertEqual(new_saved['version_id'],self.current(source)['current_version'])
        self.assertEqual(2,store.one('SELECT count(*) n FROM artifact_versions WHERE artifact_id=%s',(source['saved']['artifact_id'],))['n']);self.unchanged_original(source)
    def test_wrong_raw_sha_rejects_without_checkpoint_advance(self):
        source=self.source();task=self.task([source]);source['path'].write_bytes(source['raw']+b'SYNTHETIC deliberately corrupted test bytes')
        with self.assertRaisesRegex(ValueError,'integrity'):reparse.process(task)
        self.assertEqual({},store.one('SELECT cursor FROM pipeline_queue WHERE id=%s',(task['id'],))['cursor'])
        self.assertEqual(source['saved']['version_id'],self.current(source)['current_version']);self.unchanged_original(source)
    def test_changed_legacy_prefix_rejects_without_replacing_history(self):
        source=self.source(changed_prefix=True);task=self.task([source])
        with self.assertRaisesRegex(ValueError,'Legacy sections changed'):reparse.process(task)
        self.assertEqual({},store.one('SELECT cursor FROM pipeline_queue WHERE id=%s',(task['id'],))['cursor']);self.unchanged_original(source)
        self.assertEqual(source['saved']['version_id'],self.current(source)['current_version'])
    def test_manual_pause_and_stale_checkpoint_are_not_overwritten(self):
        source=self.source();task=self.task([source]);store.one("UPDATE pipeline_queue SET state='paused' WHERE id=%s RETURNING id",(task['id'],))
        reparse.process(task);self.assertEqual('paused',store.one('SELECT state FROM pipeline_queue WHERE id=%s',(task['id'],))['state'])
        self.assertEqual(source['saved']['version_id'],self.current(source)['current_version'])
        task2=self.task([source]);store.one('UPDATE pipeline_queue SET cursor=%s WHERE id=%s RETURNING id',(Jsonb({'offset':0,'SYNTHETIC_newer_checkpoint':True}),task2['id']))
        with self.assertRaisesRegex(ValueError,'checkpoint advanced'):reparse.process(task2)
        self.assertEqual({'offset':0,'SYNTHETIC_newer_checkpoint':True},store.one('SELECT cursor FROM pipeline_queue WHERE id=%s',(task2['id'],))['cursor'])

    def test_unreadable_only_native_upgrade_cannot_report_no_missing_listing(self):
        raw=html_fixture()
        first=raw.index(b'<div class="ltx_listing" id="code.1">')
        last=raw.index(b'</div></div>',first)+len(b'</div></div>')
        raw=raw[:first]+b'<div class="ltx_listing" id="unreadable.only"><div class="ltx_listing_data"></div></div>'+raw[last:]
        source=self.source(raw=raw);task=self.task([source]);result=reparse.process(task)
        self.assertEqual(['unreadable.only'],result.get('unreadable_code_listings'))
        self.assertNotEqual('no_missing_dom_listings',result['status'])
        self.unchanged_original(source)
