"""Synthetic OAI protocol fixtures, not a claim of real corpus coverage."""
import hashlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from rt_agent import oai


def envelope(body,verb='ListRecords'):
    return ('<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">'
            '<responseDate>2026-11-03T12:00:00Z</responseDate>'
            f'<request verb="{verb}">https://oaipmh.arxiv.org/oai</request>{body}</OAI-PMH>').encode()


def record(identifier='2511.00001',created='Mon, 03 Nov 2025 10:00:00 GMT',updated='Tue, 03 Nov 2026 10:00:00 GMT',
           categories='cs.AI cs.RO',datestamp='2026-11-03',authors='Alpha Researcher, Beta Researcher'):
    return (f'<record><header><identifier>oai:arXiv.org:{identifier}</identifier><datestamp>{datestamp}</datestamp>'
            '<setSpec>cs:cs:AI</setSpec></header><metadata><arXivRaw xmlns="http://arxiv.org/OAI/arXivRaw/">'
            f'<id>{identifier}</id><version version="v1"><date>{created}</date></version>'
            f'<version version="v2"><date>{updated}</date></version><title>SYNTHETIC OAI Paper</title><authors>{authors}</authors>'
            f'<categories>{categories}</categories><abstract>Synthetic abstract only, no fulltext.</abstract>'
            '<doi>10.0000/synthetic</doi><journal-ref>Synthetic Venue</journal-ref><license>https://example.org/synthetic-license</license>'
            '</arXivRaw></metadata></record>')


def page(records,token='',attrs=''):
    return envelope('<ListRecords>'+''.join(records)+f'<resumptionToken {attrs}>{token}</resumptionToken></ListRecords>')


def response(raw,url='https://oaipmh.arxiv.org/oai?verb=ListRecords'):
    return {'body':raw,'url':url,'raw_sha256':hashlib.sha256(raw).hexdigest(),'raw_path':'/SYNTHETIC/raw',
            'fetched_at':'2026-11-03T12:00:01+00:00'}


SCOPE={'metadata_prefix':'arXivRaw','set_spec':'cs:cs:AI','start_datestamp':'2024-11-03','end_datestamp':'2026-11-03',
       'target_start':'2024-11-03','target_end':'2026-11-02','categories':['cs.AI','cs.RO']}


class OAITests(unittest.TestCase):
    def test_getrecord_version_quotes_point_to_the_actual_envelope(self):
        raw=envelope('<GetRecord>'+record()+'</GetRecord>',verb='GetRecord')
        with patch.object(oai,'_get',return_value=response(raw,'https://oaipmh.arxiv.org/oai?verb=GetRecord')):
            found=oai.fetch_record('2511.00001')
        meta=found['candidate']['metadata']
        self.assertEqual('/OAI-PMH/GetRecord/record[1]',meta['metadata_locator']['xml_path'])
        self.assertEqual(0,meta['metadata_locator']['record_index'])
        self.assertEqual('oai:arXiv.org:2511.00001',meta['metadata_locator']['oai_identifier'])
        for version in meta['version_history']:
            self.assertEqual('/OAI-PMH/GetRecord/record[1]',version['locator']['xml_path'])
            self.assertEqual('https://oaipmh.arxiv.org/oai?verb=GetRecord',version['source_url'])

    def test_listrecords_keeps_actual_page_ordinals_and_historical_locator_shape(self):
        raw=page([record('2511.00001'),record('2511.00002')])
        found=oai.parse_page(raw,SCOPE)
        self.assertEqual(2,len(found['candidates']))
        for index,item in enumerate(found['candidates']):
            locator=item['metadata']['metadata_locator']
            self.assertEqual(f'/OAI-PMH/ListRecords/record[{index+1}]',locator['xml_path'])
            self.assertEqual(index,locator['record_index'])
            self.assertNotIn('verb',locator)

    def test_modification_date_is_not_submission_or_version_date(self):
        result=oai.parse_page(page([record()]),SCOPE)
        meta=result['candidates'][0]['metadata']
        self.assertEqual('2025-11-03',meta['first_submitted_at'][:10])
        self.assertEqual('2026-11-03',meta['oai_datestamp'])
        self.assertEqual('2026-11-03',meta['latest_version_at'][:10])
        self.assertEqual('first_submission_in_window',meta['target_membership'])
        self.assertEqual('2511.00001v2',meta['arxiv_id'])
        self.assertEqual(2,len(meta['version_history']))
        self.assertEqual('metadata_only',meta['content_status'])
        self.assertFalse(meta['fulltext_analyzed'])

    def test_old_work_with_administrative_update_is_not_new_submission(self):
        result=oai.parse_page(page([record(created='Mon, 03 Nov 2008 10:00:00 GMT')]),SCOPE)
        self.assertFalse(result['candidates'])
        self.assertEqual('first_submission_outside_target_window',result['unmatched'][0]['reason'])
        self.assertIn('raw_metadata_xml',result['unmatched'][0]['candidate']['metadata'])

    def test_optional_old_work_revision_kept_separately(self):
        result=oai.parse_page(page([record(created='Mon, 03 Nov 2008 10:00:00 GMT',updated='Mon, 02 Nov 2026 10:00:00 GMT')]),
                              dict(SCOPE,include_revisions_of_older_papers=True))
        self.assertEqual('older_work_revised_in_window',result['candidates'][0]['metadata']['target_membership'])

    def test_target_end_is_inclusive_and_later_new_work_unmatched(self):
        result=oai.parse_page(page([record('2611.00001',created='Mon, 02 Nov 2026 23:59:59 GMT'),
                                   record('2611.00002',created='Tue, 03 Nov 2026 00:00:00 GMT')]),SCOPE)
        self.assertEqual(1,len(result['candidates']))
        self.assertEqual(1,len(result['unmatched']))

    def test_raw_author_text_is_preserved_not_fake_person_split(self):
        result=oai.parse_page(page([record(authors='Doe, Jane and Group Collaboration')]),SCOPE)
        meta=result['candidates'][0]['metadata']
        self.assertEqual([],meta['authors'])
        self.assertEqual('Doe, Jane and Group Collaboration',meta['authors_raw'])
        self.assertEqual('raw_text_requires_normalization',meta['author_parsing_status'])

    def test_structured_authors_affiliation_no_version_is_not_invented(self):
        raw=envelope('<ListRecords><record><header><identifier>oai:arXiv.org:2511.00001</identifier><datestamp>2026-11-03</datestamp></header>'
            '<metadata><arXiv xmlns="http://arxiv.org/OAI/arXiv/"><id>2511.00001</id><created>2025-11-03</created><updated>2026-11-02</updated>'
            '<title>SYNTHETIC structured</title><authors><author><keyname>Doe</keyname><forenames>Jane</forenames>'
            '<affiliation>Explicit Synthetic Institute</affiliation></author></authors><categories>cs.LG</categories><abstract>Abstract</abstract>'
            '</arXiv></metadata></record></ListRecords>')
        result=oai.parse_page(raw,dict(SCOPE,metadata_prefix='arXiv',categories=['cs.LG']))
        meta=result['candidates'][0]['metadata']
        self.assertEqual('Jane Doe',meta['authors'][0]['name'])
        self.assertEqual('Explicit Synthetic Institute',meta['authors'][0]['affiliation'])
        self.assertIsNone(meta['arxiv_version'])
        self.assertEqual('not_provided_by_format',meta['version_status'])

    def test_cross_discipline_without_keywords_is_pending_not_irrelevant(self):
        result=oai.parse_page(page([record(categories='cond-mat.mtrl-sci')]),dict(SCOPE,categories=['cond-mat.mtrl-sci']))
        self.assertEqual(1,len(result['candidates']))
        self.assertEqual('undetermined_requires_topic_evidence',result['candidates'][0]['metadata']['ai_relevance_status'])

    def test_robotics_core_is_included(self):
        result=oai.parse_page(page([record(categories='cs.RO')]),SCOPE)
        self.assertEqual('core',result['candidates'][0]['metadata']['scope_class'])

    def test_all_upstream_records_returned_no_model_or_batch_truncation(self):
        result=oai.parse_page(page([record('2511.'+str(index).zfill(5)) for index in range(137)],'opaque'),SCOPE)
        self.assertEqual(137,len(result['candidates']))
        self.assertFalse(result['exhausted'])
        self.assertFalse(result['coverage']['model_filter_applied'])

    def test_opaque_resumption_token_alone_no_initial_filters(self):
        raw=page([record()],'opaque%?+==')
        with patch.object(oai.acquisition,'fetch',return_value=response(raw)) as fetch:
            first=oai.fetch_page(SCOPE)
        self.assertEqual('2024-11-03',parse_qs(urlsplit(fetch.call_args[0][0]).query)['from'][0])
        with patch.object(oai.acquisition,'fetch',return_value=response(page([record('2511.00002')])) ) as fetch:
            second=oai.fetch_page(SCOPE,first['cursor'])
        params=parse_qs(urlsplit(fetch.call_args[0][0]).query)
        self.assertEqual({'verb':['ListRecords'],'resumptionToken':['opaque%?+==']},params)
        self.assertEqual(2,second['cursor']['records_seen'])
        self.assertTrue(second['exhausted'])

    def test_token_scope_mismatch_rejected(self):
        with patch.object(oai.acquisition,'fetch',return_value=response(page([record()],'token'))):
            first=oai.fetch_page(SCOPE)
        with self.assertRaises(oai.OAIError) as caught:
            oai.fetch_page(dict(SCOPE,set_spec='cs:cs:RO'),first['cursor'])
        self.assertEqual('invalid_cursor',caught.exception.code)

    def test_no_records_is_authoritative_empty_not_unparseable_html(self):
        result=oai.parse_page(envelope('<error code="noRecordsMatch">No matching records</error>'),SCOPE)
        self.assertTrue(result['exhausted'])
        self.assertEqual(0,result['coverage']['source_total'])
        with self.assertRaises(oai.OAIError):
            oai.parse_page(b'<html><title>Access denied</title></html>',SCOPE)

    def test_bad_resumption_token_typed_and_does_not_claim_complete(self):
        with self.assertRaises(oai.OAIError) as caught:
            oai.parse_page(envelope('<error code="badResumptionToken">expired</error>'),SCOPE)
        self.assertEqual('badResumptionToken',caught.exception.code)

    def test_deleted_metadata_not_inferred_scientific_retraction(self):
        raw=page(['<record><header status="deleted"><identifier>oai:arXiv.org:2511.00001</identifier><datestamp>2026-11-02</datestamp></header></record>'])
        result=oai.parse_page(raw,SCOPE)
        self.assertEqual(1,len(result['deleted_records']))
        self.assertFalse(result['candidates'])
        self.assertIn('not proof',result['deleted_records'][0]['claim_boundary'])

    def test_unknown_source_total_is_not_local_candidate_denominator(self):
        result=oai.parse_page(page([record()]),SCOPE)
        self.assertIsNone(result['coverage']['source_total'])
        self.assertIsNone(result['coverage']['target_expected_total'])
        self.assertFalse(result['coverage']['complete_coverage_verifiable'])

    def test_changed_reported_source_count_is_not_trusted(self):
        first=oai.parse_page(page([record()],'next','completeListSize="2"'),SCOPE)
        second=oai.parse_page(page([record('2511.00002')],'','completeListSize="3"'),SCOPE,first['cursor'])
        self.assertTrue(second['coverage']['source_total_inconsistent'])
        self.assertIsNone(second['coverage']['source_total'])

    def test_malformed_record_saved_for_recovery_not_silent_success(self):
        malformed=record().replace('<title>SYNTHETIC OAI Paper</title>','')
        result=oai.parse_page(page([malformed,record('2511.00002')]),SCOPE)
        self.assertEqual(1,len(result['unparsed_records']))
        self.assertEqual(1,len(result['candidates']))
        self.assertEqual(2,result['coverage']['records_in_page'])
        self.assertFalse(result['coverage']['complete_coverage_verifiable'])

    def test_external_entities_and_truncated_xml_rejected(self):
        for raw in (b'<!DOCTYPE x [<!ENTITY x SYSTEM "file:///secret">]><OAI-PMH>&x;</OAI-PMH>',page([record()])[:-40]):
            with self.assertRaises(oai.OAIError) as caught:
                oai.parse_page(raw,SCOPE)
            self.assertEqual('oai_parse_failed',caught.exception.code)

    def test_advertised_sets_only_not_invented(self):
        result=oai.resolve_category_sets([{'set_spec':'cs:cs:AI'},{'set_spec':'stat:stat:ML'}],['cs.AI','stat.ML','cs.XX'])
        self.assertEqual({'cs.AI':'cs:cs:AI','stat.ML':'stat:stat:ML'},result['mapping'])
        self.assertEqual('cs.XX',result['missing'][0]['category'])

    def test_science_group_resolves_exact_advertised_group_not_duplicate_archive(self):
        result=oai.resolve_category_sets([{'set_spec':'q-bio'},{'set_spec':'q-bio:q-bio'},{'set_spec':'physics'}],['q-bio','physics'])
        self.assertEqual({'q-bio':'q-bio','physics':'physics'},result['mapping'])
        self.assertFalse(result['missing'])

    def test_503_preserves_retry_after(self):
        with patch.object(oai.acquisition,'fetch',side_effect=oai.acquisition.AcquisitionError('503',code='http_503',retry_after=900)):
            with self.assertRaises(oai.OAIError) as caught:
                oai.fetch_page(SCOPE)
        self.assertEqual(900,caught.exception.retry_after)
        self.assertEqual('oai_service_unavailable',caught.exception.code)


if __name__=='__main__':
    unittest.main()
