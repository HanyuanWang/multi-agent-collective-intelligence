"""Scoped acceptance and durable reports; synthetic DB fixtures, not live proof."""
import hashlib,json
from datetime import date
from pathlib import Path
import sys,uuid
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from rt_agent import acceptance,arxiv_monitor,history,store,submission_census
from test_store import IsolatedPostgresTest


class AcceptanceTests(IsolatedPostgresTest):
    def campaign(self):
        cid=store.identifier()
        return store.one('''INSERT INTO historical_campaigns(id,identity_key,target_start,target_end,
          harvest_cutoff,earliest_datestamp,config,discovery) VALUES(%s,%s,'2025-01-01','2025-01-31',
          '2025-01-31','2005-09-16',%s,%s) RETURNING *''',
          (cid,uuid.uuid4().hex,Jsonb({'synthetic':True,'core':['cs.AI'],'cross':[],'science':[],
             'required_audit_days':['2025-01-01','2025-01-15','2025-01-31']}),Jsonb({'synthetic':True})))

    def raw(self,campaign,complete=True,prefix='arXivRaw',parse_failures=0):
        return store.one('''INSERT INTO historical_partitions(id,campaign_id,identity_key,category,scope_type,set_spec,
          metadata_prefix,start_datestamp,end_datestamp,state,pagination_complete,parse_failures,pages)
          VALUES(%s,%s,%s,'cs.AI','core','cs:cs:AI',%s,'2025-01-01','2025-01-31',%s,%s,%s,1) RETURNING *''',
          (store.identifier(),campaign['id'],uuid.uuid4().hex,prefix,'completed' if complete else 'queued',complete,parse_failures))

    def reference(self,campaign):
        seeded=submission_census.seed(campaign['id'],['cs.AI']);sid=seeded['scope_ids'][0]
        store.one('''UPDATE submission_census_scopes SET source_total=0,source_ids='[]',state='verified',
          source_complete=true,first_checked_at=now(),last_checked_at=now(),verified_at=now() WHERE id=%s RETURNING id''',(sid,))
        store.one('''INSERT INTO submission_census_pages(id,scope_id,generation,page_key,request_cursor,next_cursor,
          source_total,source_ids,raw_sha256,raw_path,source_url,coverage,unparsed,exhausted,checked_at)
          VALUES(%s,%s,1,%s,'{}','{}',0,'[]',%s,'SYNTHETIC/raw.xml',
          'https://export.arxiv.org/api/query?SYNTHETIC',%s,'[]',true,now()) RETURNING id''',
          (store.identifier(),sid,uuid.uuid4().hex,'a'*64,
           Jsonb({'synthetic':True,'calendar_date_policy':arxiv_monitor.DATE_SCOPE_POLICY})))

    def strata(self,campaign):
        for day in campaign['config']['required_audit_days']:
            store.one('''INSERT INTO coverage_audits(id,campaign_id,category,sample_start,sample_end,state,source_total,
               source_ids,missing_ids,source_evidence,checked_at) VALUES(%s,%s,'cs.AI',%s,%s,'verified',0,'[]','[]',%s,now()) RETURNING id''',
              (store.identifier(),campaign['id'],day,day,Jsonb([{'coverage':{'endpoint':'https://export.arxiv.org/api/query?SYNTHETIC',
                   'raw_sha256':'a'*64,'raw_path':'SYNTHETIC/raw.xml',
                   'calendar_date_policy':arxiv_monitor.DATE_SCOPE_POLICY}}])))

    def test_strata_rejects_legacy_or_missing_policy_even_with_verified_state_and_no_gaps(self):
        for old_policy in (None,'utc-calendar-last-minute-v1'):
            campaign=self.campaign();self.strata(campaign)
            self.assertTrue(acceptance._strata(campaign,['cs.AI'])['passed'])
            row=store.one('SELECT * FROM coverage_audits WHERE campaign_id=%s ORDER BY sample_start LIMIT 1',(campaign['id'],))
            coverage=dict(row['source_evidence'][-1]['coverage'])
            if old_policy is None:coverage.pop('calendar_date_policy')
            else:coverage['calendar_date_policy']=old_policy
            store.one('UPDATE coverage_audits SET source_evidence=%s WHERE id=%s RETURNING id',
                      (Jsonb([{'coverage':coverage}]),row['id']))
            result=acceptance._strata(campaign,['cs.AI'])
            self.assertFalse(result['passed']);self.assertEqual(2,result['verified_samples'])
            self.assertEqual(row['id'],result['remaining_samples'][0]['audit_id'])
            self.assertEqual('verified',result['remaining_samples'][0]['state'])

    def test_strata_current_policy_does_not_override_incomplete_source_reference(self):
        campaign=self.campaign();self.strata(campaign)
        row=store.one('SELECT * FROM coverage_audits WHERE campaign_id=%s ORDER BY sample_start LIMIT 1',(campaign['id'],))
        store.one("UPDATE coverage_audits SET state='unverifiable_reference' WHERE id=%s RETURNING id",(row['id'],))
        self.assertFalse(acceptance._strata(campaign,['cs.AI'])['passed'])

    def supported(self):
        return [patch.object(acceptance,'_sources',return_value={'passed':True,'extensions_passed':True,'sources':[],'extensions':[]}),
          patch.object(acceptance,'_proceedings',return_value={'passed':True,'missing_providers':[],'inventories':[]}),
          patch.object(acceptance,'_known_samples',return_value={'passed':True,'samples':[]}),
          patch.object(acceptance,'_content_levels',return_value={
              'fulltext':{'passed':False,'acquired_target_papers':0},'technical_analysis':{'passed':False,'completed_target_papers':0},
              'research_links':{'passed':False}})]

    def evaluate_supported(self,campaign):
        contexts=self.supported()
        with contexts[0],contexts[1],contexts[2],contexts[3]:return acceptance.evaluate(campaign['id'])

    def test_metadata_gate_uses_independent_reference_and_does_not_require_oai_total_or_deep_analysis(self):
        campaign=self.campaign();raw=self.raw(campaign);self.reference(campaign);self.strata(campaign)
        self.assertIsNone(raw['source_total'])
        report=self.evaluate_supported(campaign)
        self.assertTrue(report['passed']);self.assertEqual('verified',report['state'])
        self.assertFalse(report['levels']['technical_analysis']['passed'])
        self.assertFalse(report['requested_product_fully_verified'])

    def test_structured_format_completed_does_not_substitute_for_raw_v1_backfill(self):
        campaign=self.campaign();self.raw(campaign,prefix='arXiv');self.reference(campaign);self.strata(campaign)
        report=self.evaluate_supported(campaign)
        self.assertFalse(report['passed'])
        raw=report['levels']['arxiv_metadata']['raw_oai']
        self.assertEqual(1,len(raw['remaining_ranges']));self.assertEqual('not_planned',raw['remaining_ranges'][0]['state'])

    def test_missing_source_denominator_and_single_stratum_cannot_verify_entire_window(self):
        campaign=self.campaign();self.raw(campaign);submission_census.seed(campaign['id'],['cs.AI'])
        report=self.evaluate_supported(campaign)
        self.assertFalse(report['passed'])
        self.assertIsNone(report['levels']['arxiv_metadata']['submission_census']['source_total'])
        self.assertEqual(3,len(report['levels']['arxiv_metadata']['stratified_checks']['remaining_samples']))

    def test_parse_failures_block_completed_partition_and_mark_definite_gap(self):
        campaign=self.campaign();self.raw(campaign,parse_failures=1);self.reference(campaign);self.strata(campaign)
        report=self.evaluate_supported(campaign)
        self.assertEqual('failed_gaps',report['state']);self.assertFalse(report['passed'])

    def test_entry_success_is_not_a_historical_inventory(self):
        campaign=self.campaign();sid='SYNTHETIC:'+uuid.uuid4().hex
        store.one('INSERT INTO source_registry(id,config,states) VALUES(%s,%s,%s) RETURNING id',
          (sid,Jsonb({'name':'SYNTHETIC source','owner_agent':'research-technology','priority':'P0','original_url':'https://example.org/research'}),Jsonb({'registered':True,'entry_readable':True,'metadata_searchable':True})))
        job=store.create_job('on_demand',{'provider':'official'},{'max_items':5,'max_seconds':30})
        store.check_source(sid,job['id'],'success',{'entry_only':True,'synthetic':True})
        result=acceptance._sources(campaign);row=next(s for s in result['sources'] if s['id']==sid)
        self.assertGreater(row['entry_check_count'],0)
        self.assertFalse(row['historical_inventory_verified']);self.assertEqual('historical_inventory_not_verified',row['blocker'])

    def test_inventory_proof_rejects_registration_local_count_and_unknown_range(self):
        start=date(2025,1,1);end=date(2025,1,31)
        self.assertFalse(acceptance._inventory_proof({'registered':True,'source_total':100},start,end))
        proof={'complete':True,'pagination_complete':True,'source_total':1,'source_ids':['SYNTHETIC'],
          'start':'2025-01-01','end':'2025-01-31','source_evidence':[{'source_url':'https://example.org/inventory','raw_sha256':'a'*64}]}
        self.assertTrue(acceptance._inventory_proof(proof,start,end))
        self.assertFalse(acceptance._inventory_proof(dict(proof,missing_ids=['SYNTHETIC']),start,end))
        self.assertFalse(acceptance._inventory_proof(dict(proof,source_evidence=[]),start,end))

    def test_completed_proceedings_without_original_page_ledger_cannot_pass(self):
        tid=store.identifier();scope={'provider':'pmlr','volume_url':'https://proceedings.mlr.press/vSYNTHETIC/'}
        store.one('''INSERT INTO pipeline_queue(id,role,kind,identity_key,payload,state,cursor) VALUES(%s,'historical','proceedings_page',%s,%s,'completed',%s) RETURNING id''',
          (tid,uuid.uuid4().hex,Jsonb({'scope':scope}),Jsonb({'volumes':[{'url':scope['volume_url']}],'volume_index':1})))
        store.one("INSERT INTO proceedings_harvests(id,provider,scope,state,pages,records_seen) VALUES(%s,'pmlr',%s,'completed',1,100) RETURNING id",(tid,Jsonb(scope)))
        result=acceptance._proceedings();row=next(r for r in result['inventories'] if r['harvest_id']==tid)
        self.assertFalse(row['bounded_manifest_verified']);self.assertFalse(row['whole_provider_history_verified'])
        self.assertEqual(1,len(row['page_ledger_gaps']))

    def proceedings_fixture(self,urls,scope=None,payload=None,pages=None):
        tid=store.identifier();scope=scope or {'provider':'pmlr','years':[2024,2025,2026],
          'target_start':'2024-11-03','target_end':'2026-11-02'}
        cursor={'volumes':[{'url':u,'format':'volume'} for u in urls],
          'manifest':{'synthetic':True,'manifest_raw_sha256':'f'*64},'volume_index':len(urls)}
        payload={'scope':scope,**(payload or {})}
        key=uuid.uuid4().hex
        if payload.get('repair_of_harvest'):
            from rt_agent.monitor_store import digest
            key='proceedings-ledger-repair:'+digest([payload['repair_of_harvest'],payload['repair_manifest_sha256'],payload['repair_volume_url']])
        with store.connection() as conn:
            conn.execute('''INSERT INTO pipeline_queue(id,role,kind,identity_key,payload,state,cursor)
              VALUES(%s,'historical','proceedings_page',%s,%s,'completed',%s)''',(tid,key,Jsonb(payload),Jsonb(cursor)))
            conn.execute("INSERT INTO proceedings_harvests(id,provider,scope,state) VALUES(%s,'pmlr',%s,'completed')",(tid,Jsonb(scope)))
            for url in pages or []:
                coverage={'provider':'pmlr','volume_url':url,'raw_sha256':'a'*64,'raw_path':'SYNTHETIC/raw',
                  'endpoint':url.rstrip('/')+'/SYNTHETIC.yaml','source_document_paper_count':1,
                  'page_start':0,'upstream_records_in_page':1,'synthetic':True}
                conn.execute('''INSERT INTO proceedings_pages(id,harvest_id,request_cursor,next_cursor,
                  candidates,unmatched,unparsed,coverage) VALUES(%s,%s,'{}','{}',1,0,0,%s)''',
                  (store.identifier(),tid,Jsonb(coverage)))
        return tid,cursor,scope

    def test_bound_native_repairs_require_whole_original_manifest_and_leave_old_gaps_visible(self):
        urls=['https://proceedings.mlr.press/v900001','https://proceedings.mlr.press/v900002']
        parent,cursor,scope=self.proceedings_fixture(urls)
        def inspect():return next(r for r in acceptance._proceedings()['inventories'] if r['harvest_id']==parent)
        first,_cursor,_scope=self.proceedings_fixture([urls[0]],scope={**scope,'volume_url':urls[0]},
          payload={'repair_of_harvest':parent,'repair_manifest_sha256':acceptance._proceedings_manifest_digest(cursor),
                   'repair_volume_url':urls[0]},pages=[urls[0]])
        row=inspect();self.assertFalse(row['bounded_manifest_verified'])
        self.assertEqual(1,len(row['page_ledger_gaps']));self.assertEqual(2,len(row['original_page_ledger_gaps']))
        self.assertEqual(first,row['equivalent_native_receipts'][0]['evidence_harvest_id'])
        second,_cursor,_scope=self.proceedings_fixture([urls[1]],scope={**scope,'volume_url':urls[1]},
          payload={'repair_of_harvest':parent,'repair_manifest_sha256':acceptance._proceedings_manifest_digest(cursor),
                   'repair_volume_url':urls[1]},pages=[urls[1]])
        with store.connection() as conn:
            pending=history.enqueue(conn,'normalization','metadata_page',uuid.uuid4().hex,{'job_id':second})
        self.assertFalse(inspect()['bounded_manifest_verified'])
        store.one("UPDATE pipeline_queue SET state='completed' WHERE id=%s RETURNING id",(pending,))
        row=inspect();self.assertTrue(row['bounded_manifest_verified']);self.assertEqual([],row['page_ledger_gaps'])
        self.assertEqual(2,len(row['original_page_ledger_gaps']));self.assertEqual(2,len(row['equivalent_native_receipts']))
        repair=next(r for r in acceptance._proceedings()['inventories'] if r['harvest_id']==first)
        self.assertFalse(repair['eligible_provider_manifest'])

    def test_repair_wrong_manifest_or_date_scope_never_fills_original_gap(self):
        url='https://proceedings.mlr.press/v900003'
        parent,cursor,scope=self.proceedings_fixture([url])
        for wrong_scope,digest in ((scope,'0'*64),({**scope,'target_start':'2025-01-01'},acceptance._proceedings_manifest_digest(cursor))):
            self.proceedings_fixture([url],scope={**wrong_scope,'volume_url':url},
              payload={'repair_of_harvest':parent,'repair_manifest_sha256':digest,'repair_volume_url':url},pages=[url])
        row=next(r for r in acceptance._proceedings()['inventories'] if r['harvest_id']==parent)
        self.assertFalse(row['bounded_manifest_verified']);self.assertEqual(1,len(row['page_ledger_gaps']))

    def test_same_pmlr_volume_in_broader_scope_proves_old_wrapper_without_rewriting_it(self):
        url='https://proceedings.mlr.press/v900004'
        parent,cursor,scope=self.proceedings_fixture([url+'/'],scope={'provider':'pmlr','years':[2025],
          'target_start':'2024-11-03','target_end':'2026-11-02'})
        other,_cursor,_scope=self.proceedings_fixture([url,'https://proceedings.mlr.press/v900005'],pages=[url])
        row=next(r for r in acceptance._proceedings()['inventories'] if r['harvest_id']==parent)
        self.assertTrue(row['bounded_manifest_verified']);self.assertEqual(1,len(row['original_page_ledger_gaps']))
        self.assertEqual(other,row['equivalent_native_receipts'][0]['evidence_harvest_id'])
        self.assertFalse(row['eligible_provider_manifest'])
        self.assertEqual(0,store.one('SELECT count(*) n FROM proceedings_pages WHERE harvest_id=%s',(parent,))['n'])

    def test_volume_ledger_never_combines_different_source_versions_or_missing_totals(self):
        proof={'source_document_paper_count':2,'page_start':0,'upstream_records_in_page':1,'raw_sha256':'a'*64,'raw_path':'SYNTHETIC/raw'}
        self.assertFalse(acceptance._proceedings_volume_ledger([proof,{**proof,'page_start':1,'raw_sha256':'b'*64}])[0])
        self.assertTrue(acceptance._proceedings_volume_ledger([proof,{**proof,'page_start':1}])[0])
        missing={**proof,'page_start':1};missing.pop('source_document_paper_count')
        self.assertFalse(acceptance._proceedings_volume_ledger([proof,missing])[0])
        zero={**proof,'source_document_paper_count':0,'upstream_records_in_page':0}
        self.assertTrue(acceptance._proceedings_volume_ledger([zero])[0])

    def report_task(self,campaign):
        with store.connection() as conn:
            tid=history.enqueue(conn,'linking','coverage_acceptance',uuid.uuid4().hex,{'campaign_id':campaign['id'],'interval_seconds':300})
        return store.one('SELECT * FROM pipeline_queue WHERE id=%s',(tid,))

    def fake_report(self,campaign):
        return {'schema_version':acceptance.VERSION,'checked_at':store.timestamp(),'campaign_id':campaign['id'],
          'state':'collecting','passed':False,'acceptance_scope':'configured_metadata_sources',
          'levels':{'technical_analysis':{'passed':False,'completed_target_papers':0}},'blockers':[{'code':'SYNTHETIC'}],
          'boundary':'SYNTHETIC test fixture, not production source evidence'}

    def test_periodic_reports_append_and_resume_outbox_without_overwriting(self):
        campaign=self.campaign();task=self.report_task(campaign);base=ROOT/'data/acceptance'/('synthetic-acceptance-'+self.schema)
        with patch.object(store,'ROOT',base),patch.object(acceptance,'evaluate',return_value=self.fake_report(campaign)):
            acceptance.process(task)
            first=store.one('SELECT * FROM coverage_acceptance_reports WHERE campaign_id=%s',(campaign['id'],))
            before=Path(first['artifact_path']).read_bytes()
            acceptance.process(store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],)))
            rows=store.rows('SELECT * FROM coverage_acceptance_reports WHERE campaign_id=%s',(campaign['id'],))
            self.assertEqual(2,len(rows));self.assertNotEqual(rows[0]['artifact_path'],rows[1]['artifact_path'])
            self.assertEqual(before,Path(first['artifact_path']).read_bytes())
            self.assertEqual(first['report_sha256'],hashlib.sha256(before).hexdigest())
            self.assertEqual('written',acceptance.summary(campaign['id'])['artifact_status'])
        current=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],))
        self.assertEqual('queued',current['state'])

    def test_pending_report_outbox_recovers_after_interrupted_file_write(self):
        campaign=self.campaign();task=self.report_task(campaign);base=ROOT/'data/acceptance'/('synthetic-acceptance-'+self.schema)
        with patch.object(store,'ROOT',base),patch.object(acceptance,'evaluate',return_value=self.fake_report(campaign)):
            with patch.object(acceptance,'_write_asset',side_effect=OSError('SYNTHETIC interrupted disk write')):
                with self.assertRaises(OSError):acceptance.process(task)
            row=store.one('SELECT * FROM coverage_acceptance_reports WHERE campaign_id=%s',(campaign['id'],))
            self.assertEqual('pending',row['artifact_status']);self.assertFalse(Path(row['artifact_path']).exists())
            acceptance.flush_pending(campaign_id=campaign['id'])
            recovered=store.one('SELECT * FROM coverage_acceptance_reports WHERE id=%s',(row['id'],))
            self.assertEqual('written',recovered['artifact_status'])
            self.assertEqual(recovered['report_sha256'],hashlib.sha256(Path(recovered['artifact_path']).read_bytes()).hexdigest())

    def test_conflicting_existing_report_asset_is_preserved_and_not_marked_written(self):
        campaign=self.campaign();task=self.report_task(campaign);base=ROOT/'data/acceptance'/('synthetic-acceptance-'+self.schema)
        with patch.object(store,'ROOT',base),patch.object(acceptance,'evaluate',return_value=self.fake_report(campaign)):
            with patch.object(acceptance,'_write_asset',side_effect=OSError('SYNTHETIC interrupted disk write')):
                with self.assertRaises(OSError):acceptance.process(task)
            row=store.one('SELECT * FROM coverage_acceptance_reports WHERE campaign_id=%s',(campaign['id'],))
            target=Path(row['artifact_path']);target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(b'SYNTHETIC existing evidence must survive')
            with self.assertRaises(ValueError):acceptance.flush_pending(campaign_id=campaign['id'])
            self.assertEqual(b'SYNTHETIC existing evidence must survive',target.read_bytes())
            self.assertEqual('pending',store.one('SELECT * FROM coverage_acceptance_reports WHERE id=%s',(row['id'],))['artifact_status'])
