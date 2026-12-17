"""Durable HTTP-proof freshness tests in retained synthetic PostgreSQL schemas.

Inserted report passes are explicit unit fixtures, not real source coverage. The
strict evaluator remains separately tested and is never invoked by this view.
"""
import hashlib,json,sys,threading,types,unittest
from concurrent.futures import Future,ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from rt_agent import acceptance,acquisition,coverage_readmodel,history,historical_api as api,monitor_store as ms,snapshot_tail,store,submission_census
from tests.test_store import IsolatedPostgresTest


class CoverageReadmodelTests(IsolatedPostgresTest):
    def setUp(self):
        # Prior synthetic pending work remains inspectable but inactive; no
        # production record is read or modified by this isolated test class.
        store.one("UPDATE pipeline_queue SET state='completed' WHERE state<>'completed' RETURNING id")
        self.cid=store.identifier();self.sid='SYNTHETIC-'+store.identifier();self.pid=store.identifier()
        self.scope=store.identifier();self.candidate=store.identifier()
        manifest={'dataset':'Cornell-University/arxiv','dataset_version':310,
          'source_url':'https://www.kaggle.com/datasets/Cornell-University/arxiv/versions/310',
          'member_name':'arxiv-metadata-oai-snapshot.json','expected_archive_bytes':3,'expected_member_bytes':100,
          'target_start':'2025-01-01','target_end':'2025-01-31','target_categories':['cs.AI'],
          'metadata_updated_at':'2025-01-15T00:00:00Z','synthetic':True}
        with store.connection() as conn:
            conn.execute('''INSERT INTO historical_campaigns(id,identity_key,target_start,target_end,harvest_cutoff,earliest_datestamp,
              config,discovery) VALUES(%s,%s,'2025-01-01','2025-01-31','2025-02-01','2007-01-01',%s,'{"synthetic":true}')''',
              (self.cid,self.cid,Jsonb({'synthetic':True,'core':['cs.AI'],'cross':[],'science':[],
                'bulk_bootstrap_asset':self.sid,'required_audit_days':['2025-01-10']})))
            conn.execute('''INSERT INTO bulk_snapshot_assets(id,source_manifest,archive_path,partial_path,state,archive_sha256,
              archive_bytes,downloaded_bytes,member_name,member_uncompressed_bytes,member_crc32,verified_at)
              VALUES(%s,%s,'SYNTHETIC/no-file.zip','SYNTHETIC/no-file.zip.part','verified',%s,3,3,
              'arxiv-metadata-oai-snapshot.json',100,123,now())''',(self.sid,Jsonb(manifest),'0'*64))
            scan=history.enqueue(conn,'historical','bulk_snapshot_scan','SYNTHETIC-scan:'+self.cid,{'snapshot_id':self.sid})
            self.scan_id=scan;conn.execute("UPDATE pipeline_queue SET state='completed' WHERE id=%s",(scan,))
            conn.execute('''INSERT INTO bulk_snapshot_scans(id,snapshot_id,line_number,total_records,matched_records,state,last_heartbeat,completed_at)
              VALUES(%s,%s,1,1,1,'completed',now(),now())''',(scan,self.sid))
            conn.execute('''INSERT INTO historical_partitions(id,campaign_id,identity_key,category,scope_type,set_spec,
              metadata_prefix,start_datestamp,end_datestamp,state,pagination_complete,completed_at,heartbeat)
              VALUES(%s,%s,%s,'cs.AI','core','SYNTHETIC:AI','arXivRaw','2025-01-08','2025-02-01','completed',true,now(),now())''',
              (self.pid,self.cid,self.pid))
            conn.execute('''INSERT INTO snapshot_oai_tails(campaign_id,snapshot_id,category,partition_id,overlap_days,source_snapshot_time)
              VALUES(%s,%s,'cs.AI',%s,7,'2025-01-15T00:00:00Z')''',(self.cid,self.sid,self.pid))
            conn.execute('''INSERT INTO submission_census_scopes(id,campaign_id,root_id,identity_key,category,start_date,end_date,
              state,source_complete,source_total,source_ids,verified_at) VALUES(%s,%s,%s,%s,'cs.AI','2025-01-01','2025-01-31',
              'verified',true,1,'["2501.90001"]',now())''',(self.scope,self.cid,self.scope,self.scope))
            conn.execute('''INSERT INTO coverage_audits(id,campaign_id,category,sample_start,sample_end,state,source_total,
              source_ids,source_evidence,checked_at) VALUES(%s,%s,'cs.AI','2025-01-10','2025-01-10','verified',1,
              '["2501.90001"]','[{"synthetic":true,"source_url":"https://example.org/SYNTHETIC","raw_sha256":"SYNTHETIC"}]',now())''',
              (store.identifier(),self.cid))
            conn.execute('''INSERT INTO research_candidates(id,candidate_key,kind,canonical_url,title,metadata)
              VALUES(%s,%s,'paper','https://example.org/SYNTHETIC','SYNTHETIC read-model fixture',
              '{"synthetic":true,"categories":["cs.AI"]}')''',(self.candidate,'arxiv:SYNTHETIC:'+self.cid))
            conn.execute('''INSERT INTO paper_index_state(candidate_id,first_submitted_at,index_date,target_membership,relevance,
              normalization_status,policy_version,submission_date_status) VALUES(%s,'2025-01-10','2025-01-10','in_target',
              'core_in_scope','normalized','SYNTHETIC','verified_v1_history')''',(self.candidate,))

    def report(self,passed=True,mutate=None,status='written'):
        asset=store.one('SELECT * FROM bulk_snapshot_assets WHERE id=%s',(self.sid,))
        scan=store.one('SELECT * FROM bulk_snapshot_scans WHERE id=%s',(self.scan_id,))
        scope=store.one('SELECT * FROM submission_census_scopes WHERE id=%s',(self.scope,))
        saved_scope={key:scope[key] for key in ('category','start_date','end_date','generation','state','source_total',
          'last_checked_at','verified_at','reference_index_updated_at')}
        saved_scope['source_unique_ids']=len(scope['source_ids'])
        doc={'campaign_id':self.cid,'target_start':'2025-01-01','target_end':'2025-01-31','categories':['cs.AI'],
          'acceptance_scope':'arxiv_configured_categories','state':'verified' if passed else 'failed_gaps',
          'checked_at':datetime.now(timezone.utc).isoformat(),'levels':{'arxiv_metadata':{'passed':passed,
          'raw_oai':{'passed':passed,'official_snapshot_bootstrap':{'snapshot_id':self.sid,'asset':asset,'scan':scan,
            'passed':passed,'tail_through':'2025-02-01'}},
          'submission_census':{'source_enumeration_complete':True,'verified_complete':passed,
            'source_reference_unique_total':1,'monthly_scopes_expected':1,'scopes':[saved_scope]},'stratified_checks':{'passed':passed}}}}
        doc=json.loads(json.dumps(doc,default=str))
        if mutate:mutate(doc)
        digest=hashlib.sha256(json.dumps(doc,ensure_ascii=False,sort_keys=True,indent=2).encode()).hexdigest()
        rid=store.identifier()
        store.one('''INSERT INTO coverage_acceptance_reports(id,campaign_id,acceptance_scope,state,report,report_sha256,
          artifact_path,artifact_status) VALUES(%s,%s,'arxiv_configured_categories',%s,%s,%s,'SYNTHETIC/report.json',%s) RETURNING id''',
          (rid,self.cid,doc['state'],Jsonb(doc),digest,status))
        return rid,doc

    def view(self):
        with patch.object(acceptance,'evaluate',side_effect=AssertionError('HTTP must not evaluate')),\
             patch.object(snapshot_tail,'progress',side_effect=AssertionError('HTTP must not compare archive IDs')),\
             patch.object(submission_census,'coverage_summary',side_effect=AssertionError('HTTP must not recheck all census identities')):
            return api.coverage(self.cid)

    def test_no_durable_report_keeps_progress_distinct_from_verified_coverage(self):
        view=self.view()
        self.assertFalse(view['verified_complete']);self.assertFalse(view['live_recomputed'])
        self.assertEqual('last_durable_report_with_freshness_check',view['verification_mode'])
        self.assertEqual(1,view['completed_partitions']);self.assertIsNone(view['source_total'])
        self.assertIsNone(view['evaluated_at']);self.assertFalse(view['submission_census']['verified_complete'])

    def test_current_failed_report_never_becomes_green_from_local_progress(self):
        rid,_=self.report(False);view=self.view()
        self.assertFalse(view['verified_complete']);self.assertEqual(rid,view['report_id'])
        self.assertFalse(view['freshness']['global_write_witnesses_checked'])
        self.assertEqual(1,view['source_total'])
        self.assertIn('last_durable_arxiv_evaluation_not_passed',view['freshness']['reasons'])
        self.assertFalse(view['submission_census']['live_recomputed'])

    def duplicate_review_report(self,declared,evaluated,digest):
        with store.connection() as conn:
            conn.execute("UPDATE historical_campaigns SET config=jsonb_set(config,'{snapshot_duplicate_review}',%s) WHERE id=%s",
                (Jsonb({'path':str(declared),'sha256':digest}),self.cid))
            conn.execute("UPDATE bulk_snapshot_scans SET duplicate_records=1,state='completed_with_gaps' WHERE id=%s",(self.scan_id,))
        def decision(doc):
            doc['levels']['arxiv_metadata']['raw_oai']['official_snapshot_bootstrap']['source_scan_readiness']={
                'duplicate_review':{'accepted':True,'evidence_path':str(evaluated),'evidence_sha256':digest,'synthetic':True}}
        return self.report(mutate=decision)

    def review_fixture(self,outside=False):
        parent=ROOT/'data' if outside else ROOT/'data/acceptance'
        p=parent/('SYNTHETIC-review-reference-'+store.identifier()+'.json')
        body=b'{"synthetic":true,"not_real_source_coverage":true}'
        with p.open('xb') as f:f.write(body)
        return p,hashlib.sha256(body).hexdigest()

    def test_duplicate_review_normalized_path_alias_requires_same_approved_pinned_file(self):
        p,digest=self.review_fixture();alias=str(p.parent)+'/../acceptance/'+p.name
        self.assertNotEqual(alias,str(p.resolve()))
        self.duplicate_review_report(alias,p.resolve(),digest)
        view=self.view();self.assertTrue(view['verified_complete'],view['freshness'])
        self.assertTrue(view['freshness']['fresh']);self.assertEqual(1,view['source_total'])

    def test_duplicate_review_rejects_different_real_files_with_same_hash(self):
        a,digest=self.review_fixture();b,other=self.review_fixture();self.assertEqual(digest,other)
        self.duplicate_review_report(a,b,digest)
        view=self.view();self.assertFalse(view['verified_complete'])
        self.assertIn('duplicate_review_reference_changed_or_missing',view['freshness']['reasons'])
        self.assertIsNone(view['source_total'])

    def test_duplicate_review_rejects_outside_approved_directory(self):
        p,digest=self.review_fixture(outside=True);self.duplicate_review_report(p,p,digest)
        view=self.view();self.assertFalse(view['verified_complete'])
        self.assertIn('duplicate_review_reference_changed_or_missing',view['freshness']['reasons'])

    def test_duplicate_review_rejects_tampered_current_bytes(self):
        p,digest=self.review_fixture();self.duplicate_review_report(p,p,digest)
        retained=p.with_name('original-'+p.name)
        with retained.open('xb') as f:f.write(p.read_bytes())
        p.write_bytes(b'{"synthetic":true,"changed":true}')
        view=self.view();self.assertFalse(view['verified_complete'])
        self.assertIn('duplicate_review_reference_changed_or_missing',view['freshness']['reasons'])

    def test_duplicate_review_rejects_missing_current_file(self):
        p=ROOT/'data/acceptance'/('SYNTHETIC-never-created-'+store.identifier()+'.json')
        self.assertFalse(p.exists());self.duplicate_review_report(p,p,'0'*64)
        view=self.view();self.assertFalse(view['verified_complete'])
        self.assertIn('duplicate_review_reference_changed_or_missing',view['freshness']['reasons'])

    def test_matching_passed_report_is_green_only_after_all_freshness_witnesses(self):
        rid,doc=self.report();view=self.view()
        self.assertTrue(view['verified_complete'],view['freshness']);self.assertTrue(view['freshness']['fresh'])
        self.assertTrue(view['freshness']['global_write_witnesses_checked']);self.assertEqual(rid,view['report_id'])
        self.assertEqual(doc['checked_at'],view['last_verified_at']);self.assertEqual(1,view['target_expected_total'])

    def test_new_candidate_write_cannot_carry_a_stale_green(self):
        _,doc=self.report()
        store.one('UPDATE research_candidates SET last_seen_at=clock_timestamp() WHERE id=%s RETURNING id',(self.candidate,))
        view=self.view();self.assertFalse(view['verified_complete']);self.assertFalse(view['freshness']['fresh'])
        self.assertIn('candidate_last_seen_after_evaluation',view['freshness']['reasons'])
        self.assertEqual(doc['checked_at'],view['last_verified_at']);self.assertIn('不代表此刻已通过',view['verification_note_zh'])

    def test_changed_date_normalization_invalidates_a_previous_pass(self):
        self.report()
        store.one("UPDATE paper_index_state SET first_submitted_at='2024-01-01',normalized_at=clock_timestamp() WHERE candidate_id=%s RETURNING candidate_id",(self.candidate,))
        view=self.view();self.assertFalse(view['verified_complete'])
        self.assertIn('paper_last_normalized_after_evaluation',view['freshness']['reasons'])

    def test_other_source_url_paper_writes_do_not_invalidate_arxiv_id_comparison(self):
        self.report();other=store.identifier()
        with store.connection() as conn:
            conn.execute("""INSERT INTO research_candidates(id,candidate_key,kind,canonical_url,title,metadata,last_seen_at)
                VALUES(%s,%s,'paper','https://example.org/SYNTHETIC-publisher','SYNTHETIC other-source paper',
                '{"synthetic":true,"categories":["cs.AI"]}',clock_timestamp())""",(other,'url:SYNTHETIC:'+other))
            conn.execute("""INSERT INTO paper_index_state(candidate_id,first_submitted_at,target_membership,relevance,
                normalization_status,policy_version,submission_date_status,normalized_at)
                VALUES(%s,'2025-01-10','in_target','core_in_scope','normalized','SYNTHETIC',
                'verified_official_publication',clock_timestamp())""",(other,))
        view=self.view();self.assertTrue(view['verified_complete'],view['freshness'])
        self.assertTrue(view['freshness']['global_write_witnesses_checked'])
        self.assertNotIn('candidate_last_seen_after_evaluation',view['freshness']['reasons'])
        self.assertNotIn('paper_last_normalized_after_evaluation',view['freshness']['reasons'])

    def test_non_arxiv_payload_without_proven_source_ledger_remains_pending(self):
        self.report()
        with store.connection() as conn:
            history.enqueue(conn,'normalization','metadata_page','source-history:SYNTHETIC-unknown:'+self.cid,
                {'job_id':'SYNTHETIC-missing-ledger','coverage':{'provider':'official_publications','raw_sha256':'b'*64},
                 'candidates':[{'kind':'paper','url':'https://example.org/SYNTHETIC-publisher',
                    'metadata':{'metadata_source':'whitelist-source-history-1','synthetic':True}}]})
        view=self.view();self.assertFalse(view['verified_complete'])
        self.assertIn('metadata_or_parse_work_pending',view['freshness']['reasons'])
        self.assertEqual(1,view['official_snapshot_bootstrap']['pending_arxiv_scope_metadata_tasks'])

    def official_url_fixture(self):
        """Retained synthetic native producer/ledger and physically pinned body."""
        source_id=store.identifier();iid=store.identifier();page_id=store.identifier();candidate_id=store.identifier()
        endpoint='https://example.org/SYNTHETIC-collection/'+iid;url='https://example.org/SYNTHETIC-paper/'+iid
        raw=acquisition.raw_dir()/('SYNTHETIC-coverage-'+iid+'.html');raw.parent.mkdir(parents=True,exist_ok=True)
        body=b'<html>SYNTHETIC official URL source; not real research proof.</html>';raw.write_bytes(body)
        digest=hashlib.sha256(body).hexdigest()
        cov={'provider':'official_publications','endpoint':endpoint,'raw_sha256':digest,'raw_path':str(raw),'unsupported_source_links':[]}
        candidate={'kind':'official_page','url':url,'title':'SYNTHETIC official URL','metadata':{
            'metadata_source':'whitelist-source-history-1','source_id':source_id,'source_url':endpoint,
            'raw_sha256':digest,'raw_path':str(raw),'synthetic':True}}
        key,_=ms.identity(candidate)
        with store.connection() as conn:
            parent=history.enqueue(conn,'historical','official_inventory','SYNTHETIC-source:'+iid,{})
            conn.execute("INSERT INTO research_jobs(id,mode,status,stage,scope,budget) VALUES(%s,'backfill','pipeline_managed','source_history_inventory',%s,'{}')",
                (parent,Jsonb({'provider':'official_inventory','source_id':source_id,'synthetic':True})))
            conn.execute("INSERT INTO source_registry(id,config,states) VALUES(%s,%s,'{}')",(source_id,Jsonb({
                'source_id':source_id,'owner_agent':'research-technology','connector':'official_html','original_url':'https://example.org/','synthetic':True})))
            conn.execute("""INSERT INTO source_history_inventories(id,identity_key,source_id,task_id,provider,target_start,target_end,scope)
                VALUES(%s,%s,%s,%s,'official_link_frontier','2025-01-01','2025-01-31',%s)""",
                (iid,'SYNTHETIC:'+iid,source_id,parent,Jsonb({'provider':'official_publications','url':'https://example.org/','synthetic':True})))
            conn.execute("""INSERT INTO source_history_pages(id,inventory_id,page_key,request_cursor,next_cursor,source_ids,raw_sha256,raw_path,source_url,coverage,exhausted)
                VALUES(%s,%s,%s,'{}','{}',%s,%s,%s,%s,%s,true)""",(page_id,iid,'SYNTHETIC',Jsonb([url]),digest,str(raw),endpoint,Jsonb(cov)))
            conn.execute("""INSERT INTO research_candidates(id,candidate_key,kind,canonical_url,title,metadata)
                VALUES(%s,%s,'official_page',%s,'SYNTHETIC official URL',%s)""",(candidate_id,key,url,Jsonb(candidate['metadata'])))
            payload={'job_id':parent,'coverage':dict(cov,source_inventory_id=iid,source_id=source_id),'candidates':[candidate],'priority':'bulk_bootstrap'}
            tid=history.enqueue(conn,'normalization','metadata_page','source-history:'+page_id,payload)
        return {'task':tid,'page':page_id,'inventory':iid,'candidate':candidate_id,'payload':payload,'raw':raw}

    def assert_official_pending(self):
        view=self.view();self.assertFalse(view['verified_complete'],view['freshness'])
        self.assertIn('metadata_or_parse_work_pending',view['freshness']['reasons'])
        self.assertEqual(1,view['official_snapshot_bootstrap']['pending_arxiv_scope_metadata_tasks'])

    def test_durably_proven_official_url_page_remains_visible_outside_arxiv_barrier(self):
        fixture=self.official_url_fixture();self.report();view=self.view()
        self.assertTrue(view['verified_complete'],view['freshness'])
        bootstrap=view['official_snapshot_bootstrap']
        self.assertEqual(0,bootstrap['pending_arxiv_scope_metadata_tasks'])
        self.assertEqual(1,bootstrap['pending_other_proven_source_metadata_tasks'])
        self.assertEqual(fixture['task'],bootstrap['pending_official_url_scope_receipts'][0]['task_id'])

    def test_official_url_page_incorrect_ledger_or_raw_receipt_remains_pending(self):
        fixture=self.official_url_fixture();self.report()
        payload=fixture['payload']
        for field,value in [('source_id','SYNTHETIC-wrong-source'),('source_inventory_id','SYNTHETIC-wrong-inventory'),('raw_sha256','0'*64)]:
            with self.subTest(field=field):
                altered=json.loads(json.dumps(payload));altered['coverage'][field]=value
                store.one('UPDATE pipeline_queue SET payload=%s WHERE id=%s RETURNING id',(Jsonb(altered),fixture['task']))
                self.assert_official_pending()
        store.one('UPDATE pipeline_queue SET payload=%s WHERE id=%s RETURNING id',(Jsonb(payload),fixture['task']))
        store.one("UPDATE source_history_pages SET source_ids='[\"https://example.org/SYNTHETIC-different\"]' WHERE id=%s RETURNING id",(fixture['page'],))
        self.assert_official_pending()

    def test_any_explicit_arxiv_field_even_invalid_keeps_official_url_pending(self):
        fixture=self.official_url_fixture();self.report();payload=fixture['payload']
        fields=['arxiv_id','canonical_arxiv_id','oai_identifier','raw_entry','raw_metadata_xml','identifiers']
        for location in ('candidate','metadata'):
            for field in fields:
                with self.subTest(location=location,field=field):
                    altered=json.loads(json.dumps(payload));obj=altered['candidates'][0]
                    if location=='metadata':obj=obj['metadata']
                    obj[field]={'arxiv':'INVALID-SYNTHETIC'} if field=='identifiers' else 'INVALID-SYNTHETIC'
                    store.one('UPDATE pipeline_queue SET payload=%s WHERE id=%s RETURNING id',(Jsonb(altered),fixture['task']))
                    self.assert_official_pending()

    def test_current_official_url_row_explicit_or_unknown_arxiv_identity_keeps_pending(self):
        fixture=self.official_url_fixture();self.report()
        metadata=fixture['payload']['candidates'][0]['metadata']
        for claim in ({'arxiv_id':'2501.90001'},{'arxiv_id':'INVALID-SYNTHETIC'},
                      {'canonical_arxiv_id':'INVALID-SYNTHETIC'},
                      {'identifiers':{'arxiv':'INVALID-SYNTHETIC'}},
                      {'identifiers':{'arxiv':{'unexpected':'SYNTHETIC'}}},
                      {'identifiers':['UNKNOWN-SYNTHETIC']}):
            with self.subTest(claim=claim):
                store.one('UPDATE research_candidates SET metadata=%s WHERE id=%s RETURNING id',
                    (Jsonb(dict(metadata,**claim)),fixture['candidate']))
                self.assert_official_pending()
        store.one('UPDATE research_candidates SET metadata=%s,canonical_url=%s WHERE id=%s RETURNING id',
            (Jsonb(metadata),'https://arxiv.org/abs/2501.90001',fixture['candidate']))
        self.assert_official_pending()

    def test_official_url_arxiv_claim_or_alias_keeps_pending(self):
        fixture=self.official_url_fixture()
        with store.connection() as conn:
            conn.execute("INSERT INTO paper_identifier_claims(id,claim_key,candidate_id,identifier_type,identifier_value,evidence) VALUES(%s,%s,%s,'arxiv','SYNTHETIC','{}')",
                (store.identifier(),'SYNTHETIC:'+fixture['task'],fixture['candidate']))
        self.report();self.assert_official_pending()

    def test_official_url_tampered_body_or_unsupported_links_keeps_pending(self):
        fixture=self.official_url_fixture();self.report()
        original=fixture['raw'].read_bytes();retained=fixture['raw'].with_suffix('.original.html');retained.write_bytes(original)
        fixture['raw'].write_bytes(b'SYNTHETIC tampered body')
        self.assert_official_pending()
        # Original evidence retained separately; a mismatch in durable parse
        # evidence also remains blocked even with the actual bytes restored.
        fixture['raw'].write_bytes(original)
        store.one("UPDATE source_history_pages SET coverage=jsonb_set(coverage,'{unsupported_source_links}','[\"https://arxiv.org/abs/SYNTHETIC\"]') WHERE id=%s RETURNING id",(fixture['page'],))
        self.assert_official_pending()

    def test_new_reference_generation_hides_stale_denominator_and_green(self):
        self.report()
        store.one("UPDATE submission_census_scopes SET generation=2,source_complete=false,source_total=NULL,source_ids='[]',state='source_changed',updated_at=clock_timestamp() WHERE id=%s RETURNING id",(self.scope,))
        view=self.view();self.assertFalse(view['verified_complete']);self.assertIsNone(view['source_total'])
        self.assertFalse(view['submission_census']['source_enumeration_complete'])
        self.assertIn('source_reference_changed_after_evaluation',view['freshness']['reasons'])

    def test_pending_metadata_prevents_green_without_running_source_validator(self):
        self.report()
        with store.connection() as conn:history.enqueue(conn,'normalization','bulk_metadata_page','SYNTHETIC-pending:'+self.cid,{'snapshot_id':self.sid})
        view=self.view();self.assertFalse(view['verified_complete'])
        self.assertEqual(1,view['official_snapshot_bootstrap']['pending_metadata_chunks'])
        self.assertIn('metadata_or_parse_work_pending',view['freshness']['reasons'])

    def test_proven_proceedings_pending_is_visible_but_not_an_arxiv_blocker(self):
        with store.connection() as conn:
            hid=history.enqueue(conn,'historical','proceedings_page','SYNTHETIC-proceedings:'+self.cid,{})
            conn.execute("INSERT INTO proceedings_harvests(id,provider,scope,pages) VALUES(%s,'acl_anthology',%s,1)",
                         (hid,Jsonb({'provider':'acl_anthology','synthetic':True})))
            conn.execute("INSERT INTO proceedings_pages(id,harvest_id,request_cursor,next_cursor,candidates,unmatched,unparsed,coverage) VALUES(%s,%s,'{}','{}',1,0,0,%s)",
                         (store.identifier(),hid,Jsonb({'raw_sha256':'a'*64,'synthetic':True})))
            tid=history.enqueue(conn,'normalization','metadata_page','proceedings:'+hid+':SYNTHETIC',
                {'job_id':hid,'coverage':{'provider':'acl_anthology','raw_sha256':'a'*64,'synthetic':True}})
        self.report();view=self.view()
        self.assertTrue(view['verified_complete'])
        self.assertEqual(0,view['official_snapshot_bootstrap']['pending_arxiv_scope_metadata_tasks'])
        self.assertEqual(1,view['official_snapshot_bootstrap']['pending_other_proven_source_metadata_tasks'])
        self.assertTrue(view['official_snapshot_bootstrap']['global_pending_metadata_states'])
        # A matching provider string without the exact source-page receipt is
        # not proof of irrelevance. Unknown origins retain the strict barrier.
        store.one("UPDATE pipeline_queue SET payload=jsonb_set(payload,'{coverage,raw_sha256}',%s) WHERE id=%s RETURNING id",(Jsonb('b'*64),tid))
        view=self.view();self.assertFalse(view['verified_complete'])
        self.assertIn('metadata_or_parse_work_pending',view['freshness']['reasons'])

    def test_scope_asset_or_report_integrity_mismatch_never_exposes_green(self):
        rid,_=self.report()
        store.one("UPDATE coverage_acceptance_reports SET report_sha256=%s WHERE id=%s RETURNING id",('f'*64,rid))
        view=self.view();self.assertFalse(view['verified_complete']);self.assertIsNone(view['last_verified_at'])
        self.assertIn('durable_report_integrity_or_outbox_pending',view['freshness']['reasons'])
        self.report()
        store.one('UPDATE bulk_snapshot_assets SET archive_sha256=%s WHERE id=%s RETURNING id',('1'*64,self.sid))
        view=self.view();self.assertFalse(view['verified_complete']);self.assertIsNone(view['source_total'])
        self.assertIn('snapshot_asset_differs_from_evaluation',view['freshness']['reasons'])

    def test_missing_category_scope_cannot_use_local_counts_as_source_denominator(self):
        self.report()
        store.one("UPDATE historical_campaigns SET config=jsonb_set(config,'{core}','[\"cs.AI\",\"cs.LG\"]') WHERE id=%s RETURNING id",(self.cid,))
        view=self.view();self.assertEqual(2,view['submission_census']['monthly_scopes_expected'])
        self.assertIsNone(view['target_expected_total']);self.assertFalse(view['verified_complete'])
        self.assertEqual('cs.LG',view['submission_census']['missing_reference_scopes'][0]['category'])

    def test_latest_failed_or_pending_report_does_not_fall_back_to_old_green(self):
        self.report();latest,_=self.report(False);view=self.view()
        self.assertEqual(latest,view['report_id']);self.assertFalse(view['verified_complete'])
        pending,_=self.report(True,status='pending');view=self.view()
        self.assertEqual(pending,view['report_id']);self.assertFalse(view['verified_complete'])

    def test_write_witness_timeout_stays_unverified(self):
        self.report()
        with store.connection() as conn:
            conn.execute('LOCK TABLE research_candidates IN ACCESS EXCLUSIVE MODE')
            view=self.view()
        self.assertFalse(view['verified_complete']);self.assertIn('runtime_read_incomplete',view['freshness']['reasons'])
        self.assertTrue(view['freshness']['read_errors'])

    def test_source_changed_during_evaluation_cannot_hide_behind_its_end_timestamp(self):
        self.report()
        store.one('UPDATE submission_census_scopes SET generation=2,updated_at=clock_timestamp() WHERE id=%s RETURNING id',(self.scope,))
        # Simulate an evaluation that recorded the prior generation, then set
        # checked_at only after this concurrent source generation change.
        row=store.one('SELECT * FROM coverage_acceptance_reports WHERE campaign_id=%s ORDER BY created_at DESC LIMIT 1',(self.cid,))
        doc=row['report'];doc['checked_at']=datetime.now(timezone.utc).isoformat()
        digest=hashlib.sha256(json.dumps(doc,ensure_ascii=False,sort_keys=True,indent=2).encode()).hexdigest()
        store.one('UPDATE coverage_acceptance_reports SET report=%s,report_sha256=%s WHERE id=%s RETURNING id',(Jsonb(doc),digest,row['id']))
        view=self.view();self.assertFalse(view['verified_complete']);self.assertIsNone(view['source_total'])
        self.assertIn('source_scope_witnesses_differ_from_evaluation',view['freshness']['reasons'])

    def test_inconsistent_saved_source_denominator_never_allows_green(self):
        self.report(mutate=lambda doc:doc['levels']['arxiv_metadata']['submission_census'].update(source_reference_unique_total=999))
        view=self.view();self.assertIsNone(view['source_total']);self.assertFalse(view['verified_complete'])
        self.assertIn('source_reference_denominator_not_reusable',view['freshness']['reasons'])


class CountCoalescingTests(unittest.TestCase):
    def harness(self,waiters,fail_first=False):
        ready=threading.Event();all_waiting=threading.Event();guard=threading.Lock()
        observed={'query_calls':0,'waiters':0,'statements':[]}
        class TrackingFuture(Future):
            def result(self,*args,**kwargs):
                if not self.done():
                    with guard:
                        observed['waiters']+=1
                        if observed['waiters']>=waiters:all_waiting.set()
                return super().result(*args,**kwargs)
        class Cursor:
            def fetchone(self):
                ready.set()
                if not all_waiting.wait(3):raise AssertionError('Concurrent count callers did not join the same query')
                if fail_first and observed['query_calls']==1:raise RuntimeError('SYNTHETIC count query failure')
                return {'metadata_target_total':5}
        class Connection:
            def execute(self,sql,args=()):
                observed['statements'].append(sql)
                if sql=='SELECT SYNTHETIC_COUNTS':
                    observed['query_calls']+=1
                    return Cursor()
        @contextmanager
        def connect():yield Connection()
        fake_store=types.SimpleNamespace(connection=connect,timestamp=lambda:'SYNTHETIC-count-snapshot-as-of')
        return fake_store,TrackingFuture,observed,ready

    def test_concurrent_refreshes_share_one_exact_snapshot_but_completed_results_are_not_cached(self):
        fake,future,observed,ready=self.harness(2)
        with patch.object(coverage_readmodel,'store',fake),patch.object(coverage_readmodel,'Future',future),\
             patch.object(coverage_readmodel,'_COUNT_INFLIGHT',None):
            with ThreadPoolExecutor(max_workers=3) as pool:
                first=pool.submit(coverage_readmodel.count_snapshot,'SELECT SYNTHETIC_COUNTS',())
                self.assertTrue(ready.wait(3))
                others=[pool.submit(coverage_readmodel.count_snapshot,'SELECT SYNTHETIC_COUNTS',()) for _ in range(2)]
                results=[task.result(timeout=5) for task in [first]+others]
            self.assertEqual(1,observed['query_calls']);self.assertEqual([False,True,True],sorted(result[2] for result in results))
            self.assertTrue(all(result[1]=='SYNTHETIC-count-snapshot-as-of' for result in results))
            results[0][0]['client_only']='must not alter another response'
            self.assertNotIn('client_only',results[1][0])
            again=coverage_readmodel.count_snapshot('SELECT SYNTHETIC_COUNTS',())
            self.assertEqual(2,observed['query_calls']);self.assertFalse(again[2])
            self.assertEqual(2,observed['statements'].count("SET LOCAL work_mem='64MB'"))
            self.assertTrue(all('SET work_mem' not in sql for sql in observed['statements']))

    def test_count_failure_releases_all_waiters_and_next_request_can_retry(self):
        fake,future,observed,ready=self.harness(1,True)
        with patch.object(coverage_readmodel,'store',fake),patch.object(coverage_readmodel,'Future',future),\
             patch.object(coverage_readmodel,'_COUNT_INFLIGHT',None):
            with ThreadPoolExecutor(max_workers=2) as pool:
                first=pool.submit(coverage_readmodel.count_snapshot,'SELECT SYNTHETIC_COUNTS',())
                self.assertTrue(ready.wait(3))
                second=pool.submit(coverage_readmodel.count_snapshot,'SELECT SYNTHETIC_COUNTS',())
                for task in (first,second):
                    with self.assertRaisesRegex(RuntimeError,'count query failure'):task.result(timeout=5)
            self.assertEqual(1,observed['query_calls'])
            result=coverage_readmodel.count_snapshot('SELECT SYNTHETIC_COUNTS',())
            self.assertEqual({'metadata_target_total':5},result[0]);self.assertEqual(2,observed['query_calls'])


if __name__=='__main__':
    import unittest
    unittest.main()
