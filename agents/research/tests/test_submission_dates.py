"""Original submission proofs, revision conflicts and coarse publisher dates."""
import unittest
import copy
from datetime import date
from rt_agent import submission_dates as dates

class SubmissionDateTests(unittest.TestCase):
    def snapshot(self):
        source='https://www.kaggle.com/datasets/Cornell-University/arxiv/versions/310'
        member='arxiv-metadata-oai-snapshot.json'
        receipt={'id':'SYNTHETIC snapshot','state':'verified','verified_at':'2026-11-03T00:00:00+00:00',
          'archive_sha256':'a'*64,'archive_bytes':100,'downloaded_bytes':100,
          'member_name':member,'member_uncompressed_bytes':1000,'member_crc32':123,
          'source_manifest':{'dataset':'Cornell-University/arxiv','dataset_version':310,
            'source_url':source,'member_name':member,'expected_archive_bytes':100,'expected_member_bytes':1000}}
        locator={'snapshot_asset_id':receipt['id'],'archive_sha256':'a'*64,'member':member,
          'line_number':3,'member_byte_offset':100,'raw_record_bytes':200,'raw_record_sha256':'b'*64}
        metadata={'metadata_source':'arxiv_official_kaggle_snapshot','snapshot_asset_id':receipt['id'],
          'archive_sha256':'a'*64,'source_url':source,'first_submitted_at':'2026-10-15',
          'metadata_locator':locator,'first_submission_status':'verified_snapshot_v1_history',
          'version_history':[{'version':'v1','date':'2025-01-04T12:00:00+00:00','source_url':source,
             'locator':dict(locator,field='versions.created',version='v1')}]}
        return metadata,receipt

    def proof(self,value='2026-07-09T10:17:22+00:00'):
        return {'oai_metadata_prefix':'arXivRaw','source_url':'https://oaipmh.arxiv.org/oai?verb=GetRecord',
          'raw_sha256':'a'*64,'first_submitted_at':'2026-10-15','created':'2026-10-15',
          'version_history':[{'version':'v1','date':value},{'version':'v3','date':'2026-10-15'}]}

    def test_explicit_v1_beats_created_revision_claim(self):
        result=dates.resolve(self.proof())
        self.assertEqual(date(2026,7,9),result['first'])
        self.assertEqual('verified_v1_history',result['status'])
        self.assertEqual('2026-10-15',result['evidence']['source_created_at'])

    def test_new_weak_claim_cannot_replace_verified_original_date(self):
        initial=dates.resolve(self.proof())
        prior={'first_submitted_at':initial['first'],'submission_date_status':initial['status'],'submission_date_evidence':initial['evidence']}
        later=dates.resolve({'first_submitted_at':'2026-10-15'},prior)
        self.assertEqual(initial['first'],later['first'])
        self.assertEqual(initial['status'],later['status'])

    def test_conflicting_verified_dates_require_review_without_blind_minimum(self):
        initial=dates.resolve(self.proof())
        prior={'first_submitted_at':initial['first'],'submission_date_status':initial['status'],'submission_date_evidence':initial['evidence']}
        later=dates.resolve(self.proof('2026-07-08'),prior)
        self.assertEqual('date_conflict_needs_review',later['status'])
        self.assertEqual(date(2026,7,9),later['first'])

    def test_structured_created_alone_is_only_an_unverified_claim(self):
        self.assertEqual('unverified_source_claim',dates.resolve({'created':'2026-10-15'})['status'])

    def structured(self):
        return {'metadata_source':'arxiv_official_oai_pmh','oai_metadata_prefix':'arXiv',
                'source_created_at':'2026-10-15','first_submitted_at':'2026-10-15',
                'source_url':'https://oaipmh.arxiv.org/oai?SYNTHETIC-created',
                'raw_sha256':'c'*64,'version_history':[]}

    def test_structured_oai_created_is_retained_as_evidence_without_an_asserted_date(self):
        metadata=self.structured();original=copy.deepcopy(metadata)
        result=dates.resolve(metadata)
        self.assertTrue(dates.is_structured_created_only(metadata))
        self.assertIsNone(result['first'])
        self.assertEqual('unverified_source_created_date',result['status'])
        self.assertEqual('2026-10-15',result['evidence']['source_created_at'])
        self.assertEqual('2026-10-15',result['evidence']['claimed_first_submitted_at'])
        self.assertEqual(metadata['source_url'],result['evidence']['source_url'])
        self.assertEqual(original,metadata)

    def test_structured_oai_clears_prior_weak_date_and_replay_preserves_its_evidence(self):
        metadata=self.structured()
        prior={'first_submitted_at':date(2026,10,15),'submission_date_status':'unverified_source_claim',
               'submission_date_evidence':{'source_url':'SYNTHETIC original source claim'}}
        result=dates.resolve(metadata,prior)
        self.assertIsNone(result['first'])
        self.assertEqual('2026-10-15',result['evidence']['superseded_weak_date']['first_submitted_at'])
        replay=dates.resolve(metadata,{'first_submitted_at':None,'submission_date_status':result['status'],
                                      'submission_date_evidence':result['evidence']})
        self.assertEqual(result,replay)
        sparse=dates.resolve({k:v for k,v in metadata.items() if k not in ('first_submitted_at','source_created_at')},prior)
        self.assertIsNone(sparse['first'])

    def test_structured_oai_preserves_every_strong_prior_and_conflict(self):
        for status in dates.VERIFIED|{'date_conflict_needs_review'}:
            prior={'first_submitted_at':date(2025,1,4),'submission_date_status':status,
                   'submission_date_evidence':{'source_url':'SYNTHETIC stronger proof'}}
            with self.subTest(status=status):
                result=dates.resolve(self.structured(),prior)
                self.assertEqual(prior['first_submitted_at'],result['first'])
                self.assertEqual(status,result['status'])
                self.assertEqual(prior['submission_date_evidence'],result['evidence'])

    def test_api_published_claim_is_distinct_from_structured_created(self):
        api={'discovery':'arxiv_official_api','first_submitted_at':'2025-01-04T12:00:00Z',
             'raw_entry':{'published':'2025-01-04T12:00:00Z'},'source_url':'https://export.arxiv.org/api/query?SYNTHETIC'}
        self.assertFalse(dates.is_structured_created_only(api))
        self.assertEqual(date(2025,1,4),dates.resolve(api)['first'])
        merged=dict(self.structured(),**api)
        self.assertFalse(dates.is_structured_created_only(merged))
        self.assertEqual(date(2025,1,4),dates.resolve(merged)['first'])
        merged['first_submitted_at']='2026-10-15'
        self.assertTrue(dates.is_structured_created_only(merged))
        self.assertIsNone(dates.resolve(merged)['first'])

    def test_structured_guard_requires_exact_source_format_and_no_valid_v1(self):
        for altered in (dict(self.structured(),metadata_source='arxiv_official_api'),
                        dict(self.structured(),oai_metadata_prefix='arXivRaw'),
                        dict(self.structured(),version_history=[{'version':'v1','date':'2025-01-04'}])):
            self.assertFalse(dates.is_structured_created_only(altered))
        for malformed in (None,'v1',42,[None],[{'version':'v1','date':'invalid'}]):
            self.assertTrue(dates.is_structured_created_only(dict(self.structured(),version_history=malformed)))

    def test_month_precision_produces_bounds_not_a_fabricated_submission_day(self):
        self.assertEqual((date(2026,7,1),date(2026,7,31),'month'),dates.publication_bounds({'publication_date':'2026-07','publication_date_precision':'month'}))
        self.assertEqual((None,None,'month'),dates.publication_bounds({'publication_date':'2026-99','publication_date_precision':'month'}))

    def test_snapshot_date_requires_complete_receipt_and_record_locator(self):
        metadata,receipt=self.snapshot()
        result=dates.resolve(metadata,snapshot_receipt=receipt)
        self.assertEqual(date(2025,1,4),result['first'])
        self.assertEqual('verified_snapshot_v1_history',result['status'])
        self.assertEqual(metadata['metadata_locator'],result['evidence']['locator'])
        self.assertEqual('a'*64,result['evidence']['archive_sha256'])

    def test_snapshot_caller_flags_and_raw_prefix_cannot_bypass_receipt(self):
        metadata,receipt=self.snapshot()
        metadata['oai_metadata_prefix']='arXivRaw'
        for missing in (None,{},dict(receipt,state='downloaded')):
            with self.subTest(receipt=bool(missing)):
                result=dates.resolve(metadata,snapshot_receipt=missing)
                self.assertEqual('unverified_source_claim',result['status'])
                self.assertEqual(date(2026,10,15),result['first'])

    def test_snapshot_incomplete_archive_member_or_manifest_is_never_verified(self):
        metadata,receipt=self.snapshot()
        bad=[dict(receipt,archive_sha256='invalid'),dict(receipt,archive_sha256='c'*64),
             dict(receipt,archive_bytes=99),dict(receipt,downloaded_bytes=99),
             dict(receipt,verified_at=None),dict(receipt,member_crc32=None),
             dict(receipt,member_crc32=-1),dict(receipt,member_crc32=2**32),
             dict(receipt,member_name='different-member'),dict(receipt,member_uncompressed_bytes=999)]
        for key,value in [('dataset','Unrelated/arxiv'),('dataset_version',309),
                          ('source_url','https://example.org/unrelated'),('expected_member_bytes',999),
                          ('expected_archive_bytes',99)]:
            altered=copy.deepcopy(receipt);altered['source_manifest'][key]=value;bad.append(altered)
        for altered in bad:
            with self.subTest(altered=altered):
                self.assertEqual('unverified_source_claim',dates.resolve(metadata,snapshot_receipt=altered)['status'])

    def test_snapshot_wrong_record_or_version_proof_is_never_verified(self):
        metadata,receipt=self.snapshot()
        for field,value in [('snapshot_asset_id','different'),('archive_sha256','c'*64),
                            ('member','different'),('line_number',0),('member_byte_offset',-1),
                            ('member_byte_offset',999),('raw_record_bytes',0),('raw_record_sha256','invalid')]:
            altered=copy.deepcopy(metadata);altered['metadata_locator'][field]=value
            with self.subTest(locator=field):
                self.assertEqual('unverified_source_claim',dates.resolve(altered,snapshot_receipt=receipt)['status'])
        for field,value in [('source_url','https://example.org'),('locator',{}),('locator',None)]:
            altered=copy.deepcopy(metadata);altered['version_history'][0][field]=value
            self.assertEqual('unverified_source_claim',dates.resolve(altered,snapshot_receipt=receipt)['status'])

    def test_snapshot_preserves_raw_proof_or_conflicts_and_weak_followups_cannot_clear_review(self):
        metadata,receipt=self.snapshot()
        prior={'first_submitted_at':date(2025,1,4),'submission_date_status':'verified_v1_history',
               'submission_date_evidence':{'source_url':'SYNTHETIC official Raw v1 source'}}
        agreed=dates.resolve(metadata,prior,receipt)
        self.assertEqual('verified_v1_history',agreed['status'])
        self.assertEqual(prior['submission_date_evidence'],agreed['evidence'])
        metadata['version_history'][0]['date']='2025-01-05T12:00:00+00:00'
        conflict=dates.resolve(metadata,prior,receipt)
        self.assertEqual('date_conflict_needs_review',conflict['status'])
        self.assertEqual(prior['first_submitted_at'],conflict['first'])
        unresolved={'first_submitted_at':conflict['first'],'submission_date_status':conflict['status'],
                    'submission_date_evidence':conflict['evidence']}
        for incoming in ({'first_submitted_at':'2026-10-15'},metadata):
            later=dates.resolve(incoming,unresolved,receipt)
            self.assertEqual(conflict,later)

    def test_malformed_snapshot_version_list_never_grants_v1_verification(self):
        metadata,receipt=self.snapshot()
        for versions in (None,'v1',42,[None],[{'version':'v1','date':'not a date'}]):
            altered=copy.deepcopy(metadata);altered['version_history']=versions
            self.assertEqual('unverified_source_claim',dates.resolve(altered,snapshot_receipt=receipt)['status'])

