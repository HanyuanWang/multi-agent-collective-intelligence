"""Cached primary-publication evidence and two-field updates, not corpus proof."""
import copy,gzip,hashlib,json,sys,tempfile,unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from rt_agent import normalization,pmlr_date_validation as validation,store
from tests.test_store import IsolatedPostgresTest


def cached_fixture(root):
    rawroot=root/'data/raw';rawroot.mkdir(parents=True,exist_ok=True)
    quote='Published as Volume 1 by the Proceedings of Machine Learning Research on 9 January 2025'
    raw=('<html><head><meta name="description" content="'+quote+'"></head><body>'
      '<div class="paper"><a href="paper.html">abs</a></div></body></html>').encode()
    sha=hashlib.sha256(raw).hexdigest();path=rawroot/sha
    path.write_bytes(raw)
    evidence={'url':'https://proceedings.mlr.press/v1/','raw_path':str(path),'raw_sha256':sha,
      'publication_evidence':quote,'online_publication_date':'2025-01-09'}
    metadata={'metadata_source':'pmlr','publication_date':'2025-01-09','publication_date_precision':'day',
      'publication_date_basis':'official_volume_online_publication_date','publication_date_evidence':evidence,
      'raw_path':str(path),'raw_sha256':sha,'citation_issued_date':'2025-07-20','synthetic':True}
    row={'candidate_key':'SYNTHETIC','canonical_url':'https://proceedings.mlr.press/v1/paper.html',
      'current_metadata_version':'SYNTHETIC-version','metadata_hash':'0'*64,'version_label':'version_unknown',
      'selected_metadata':metadata,'index_state':{'candidate_id':'SYNTHETIC','submission_date_status':'unverified_source_claim',
        'first_submitted_at':None,'publication_date':date(2025,1,9),'index_date':date(2025,1,9),
        'date_basis':'official_publication_date','date_precision':'day','target_membership':'in_target'}}
    return rawroot,row


class PrimaryDateEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(tempfile.mkdtemp(prefix='rt-SYNTHETIC-primary-date-'))
        rawroot,self.row=cached_fixture(self.root)
        self.patcher=patch.object(validation,'RAW_ROOT',rawroot);self.patcher.start();self.addCleanup(self.patcher.stop)

    def test_primary_online_day_and_exact_abs_membership_override_neither_citation_nor_version(self):
        result=validation.validate(self.row)
        self.assertTrue(result['accepted']);self.assertEqual('2025-01-09',result['proof']['publication_date'])
        self.assertEqual('abs',result['proof']['paper_membership_locator']['anchor_text'])
        self.assertEqual('version_unknown',result['proof']['metadata_version_label'])
        self.assertIsNone(self.row['index_state']['first_submitted_at'])

    def test_conference_or_bibliographic_proxy_and_coarse_or_conflicting_claims_never_upgrade(self):
        cases=[('publication_date_basis','publisher_bibliographic_date_not_arxiv_submission'),
          ('publication_date','2025-01-01'),('publication_date_precision','month')]
        for field,value in cases:
            with self.subTest(field=field):
                row=copy.deepcopy(self.row);row['selected_metadata'][field]=value
                self.assertFalse(validation.validate(row)['accepted'])
        row=copy.deepcopy(self.row);row['index_state']['first_submitted_at']=date(2024,1,1)
        self.assertIn('first_submission',validation.validate(row)['reason'])
        row=copy.deepcopy(self.row);row['index_state']['submission_date_status']='date_conflict_needs_review'
        self.assertIn('preserved',validation.validate(row)['reason'])

    def test_wrong_header_hash_missing_cache_or_unlisted_paper_never_count_as_primary_proof(self):
        row=copy.deepcopy(self.row);row['selected_metadata']['publication_date_evidence']['raw_sha256']='f'*64
        self.assertIn('digest_mismatch',validation.validate(row)['reason'])
        row=copy.deepcopy(self.row);row['selected_metadata']['publication_date_evidence']['raw_path']=str(self.root/'data/raw/not-present')
        self.assertIn('missing',validation.validate(row)['reason'])
        row=copy.deepcopy(self.row);row['canonical_url']='https://proceedings.mlr.press/v1/not-listed.html'
        self.assertIn('not_listed',validation.validate(row)['reason'])
        row=copy.deepcopy(self.row);row['selected_metadata']['publication_date_evidence']['url']='https://proceedings.mlr.press/v2/'
        self.assertIn('volume_mismatch',validation.validate(row)['reason'])

    def test_date_claim_is_not_enough_when_cached_primary_header_has_no_publication_day(self):
        row=copy.deepcopy(self.row);raw=b'<html><meta name="description" content="SYNTHETIC conference held July 2025"><a href="paper.html">abs</a></html>'
        sha=hashlib.sha256(raw).hexdigest();path=validation.RAW_ROOT/sha;path.write_bytes(raw)
        row['selected_metadata']['publication_date_evidence'].update(raw_path=str(path),raw_sha256=sha)
        self.assertIn('no_explicit_primary',validation.validate(row)['reason'])


class PublicationIndexBackfillTests(IsolatedPostgresTest):
    def setUp(self):
        store.one("UPDATE paper_index_state SET submission_date_status='SYNTHETIC_previous_fixture' RETURNING candidate_id")
        self.root=Path(tempfile.mkdtemp(prefix='rt-SYNTHETIC-publication-backfill-'))
        (self.root/'data/acceptance').mkdir(parents=True)
        rawroot,fixture=cached_fixture(self.root)
        for obj,key,value in ((validation,'RAW_ROOT',rawroot),(store,'ROOT',self.root)):
            patcher=patch.object(obj,key,value);patcher.start();self.addCleanup(patcher.stop)
        self.cid=store.identifier();self.vid=store.identifier();meta=fixture['selected_metadata']
        self.meta=meta;self.key='SYNTHETIC:'+self.cid
        with store.connection() as conn:
            conn.execute('''INSERT INTO research_candidates(id,candidate_key,kind,canonical_url,title,metadata,current_metadata_version)
              VALUES(%s,%s,'paper','https://proceedings.mlr.press/v1/paper.html','SYNTHETIC publication fixture',%s,%s)''',
              (self.cid,self.key,Jsonb(meta),self.vid))
            conn.execute('''INSERT INTO candidate_versions(id,candidate_id,version_label,metadata_hash,metadata,source_url)
              VALUES(%s,%s,'version_unknown',%s,%s,'https://proceedings.mlr.press/v1/paper.html')''',
              (self.vid,self.cid,validation.digest(meta),Jsonb(meta)))
            conn.execute('''INSERT INTO paper_index_state(candidate_id,first_submitted_at,publication_date,index_date,target_membership,
              relevance,normalization_status,policy_version,date_basis,date_precision)
              VALUES(%s,NULL,'2025-01-09','2025-01-09','in_target','undetermined','normalized','SYNTHETIC','official_publication_date','day')''',(self.cid,))

    def index(self):return store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s',(self.cid,))
    def sources(self):
        return (store.one('SELECT * FROM research_candidates WHERE id=%s',(self.cid,)),
          store.rows('SELECT * FROM candidate_versions WHERE candidate_id=%s ORDER BY id',(self.cid,)))

    def test_dry_run_is_read_only_and_apply_only_changes_two_fields_after_full_backup(self):
        old=self.index();sources=self.sources();plan=validation.dry_run()
        self.assertEqual(1,plan['accepted_count']);self.assertEqual(old,self.index());self.assertEqual(sources,self.sources())
        result=validation.apply_plan(plan['record'],plan['sha256']);self.assertEqual(1,result['changed'])
        after=self.index()
        self.assertEqual('verified_official_publication',after['submission_date_status'])
        self.assertEqual('2025-01-09',after['submission_date_evidence']['publication_date'])
        for field in old:
            if field not in ('submission_date_status','submission_date_evidence'):self.assertEqual(old[field],after[field],field)
        self.assertIsNone(after['first_submitted_at']);self.assertEqual(sources,self.sources())
        backup=Path(result['backup']['path'])
        self.assertEqual(hashlib.sha256(backup.read_bytes()).hexdigest(),result['backup']['sha256'])
        with gzip.open(backup,'rt',encoding='utf-8') as stream:saved=json.load(stream)
        self.assertEqual(json.loads(json.dumps(old,default=str)),saved['source_rows'][0]['index_state'])
        second=validation.apply_plan(plan['record'],plan['sha256'])
        self.assertEqual(0,second['changed']);self.assertIsNone(second['backup']);self.assertEqual(after,self.index())

    def test_review_digest_and_backing_primary_evidence_are_rechecked(self):
        plan=validation.dry_run();old=self.index()
        with self.assertRaisesRegex(ValueError,'digest_mismatch'):validation.apply_plan(plan['record'],'f'*64)
        self.assertEqual(old,self.index())
        evidence=self.meta['publication_date_evidence'];path=Path(evidence['raw_path']);path.write_bytes(path.read_bytes()+b'\nSYNTHETIC changed source')
        result=validation.apply_plan(plan['record'],plan['sha256'])
        self.assertEqual(0,result['changed']);self.assertEqual(old,self.index());self.assertIsNone(result['backup'])
        self.assertEqual(1,result['skipped']['cached_volume_digest_mismatch'])

    def test_known_verified_or_conflicting_state_after_review_is_preserved(self):
        plan=validation.dry_run()
        for status in ('verified_official_publication','verified_v1_history','date_conflict_needs_review'):
            with self.subTest(status=status):
                store.one('UPDATE paper_index_state SET submission_date_status=%s WHERE candidate_id=%s RETURNING candidate_id',(status,self.cid))
                before=self.index();result=validation.apply_plan(plan['record'],plan['sha256'])
                self.assertEqual(0,result['changed']);self.assertEqual(before,self.index());self.assertIsNone(result['backup'])

    def test_backup_failure_prevents_any_index_or_source_change(self):
        plan=validation.dry_run();old=self.index();sources=self.sources()
        with patch.object(validation,'_backup',side_effect=OSError('SYNTHETIC backup failure')):
            with self.assertRaisesRegex(OSError,'backup failure'):validation.apply_plan(plan['record'],plan['sha256'])
        self.assertEqual(old,self.index());self.assertEqual(sources,self.sources())

    def test_reclassification_after_backfill_keeps_primary_proof_and_publication_day(self):
        plan=validation.dry_run();validation.apply_plan(plan['record'],plan['sha256'])
        before=self.index();sources=self.sources()
        candidate={'url':'https://proceedings.mlr.press/v1/paper.html','kind':'paper',
          'title':'SYNTHETIC reclassification','metadata':self.meta}
        normalization.save_classification(self.cid,self.vid,candidate)
        after=self.index();self.assertEqual('verified_official_publication',after['submission_date_status'])
        self.assertEqual(before['publication_date'],after['publication_date']);self.assertEqual(before['index_date'],after['index_date'])
        self.assertIsNone(after['first_submitted_at']);self.assertEqual(sources,self.sources())
        self.assertEqual(self.meta['publication_date_evidence']['raw_sha256'],after['submission_date_evidence']['raw_sha256'])
        # The existing normalizer derives exact bounds from a proven day; the
        # bounded backfill itself intentionally left both original bounds NULL.
        self.assertIsNone(before['date_lower_bound']);self.assertEqual(date(2025,1,9),after['date_lower_bound'])
        self.assertEqual(after['date_lower_bound'],after['date_upper_bound'])

    def test_reclassification_without_primary_header_or_with_tampered_claim_is_not_verified(self):
        base={'url':'https://proceedings.mlr.press/v1/paper.html','kind':'paper','title':'SYNTHETIC invalid claim','metadata':self.meta}
        for kind in ('bibliographic_proxy','wrong_date','wrong_header_hash','unlisted_url'):
            with self.subTest(kind=kind):
                candidate=copy.deepcopy(base)
                if kind=='bibliographic_proxy':candidate['metadata']['publication_date_basis']='publisher_bibliographic_date_not_arxiv_submission'
                elif kind=='wrong_date':candidate['metadata']['publication_date']='2025-01-01'
                elif kind=='wrong_header_hash':candidate['metadata']['publication_date_evidence']['raw_sha256']='f'*64
                else:candidate['url']='https://proceedings.mlr.press/v1/not-listed.html'
                normalization.save_classification(self.cid,self.vid,candidate)
                self.assertEqual('unverified_official_publication_date',self.index()['submission_date_status'])
                self.assertIsNone(self.index()['first_submitted_at'])

    def test_sparse_reclassification_preserves_still_valid_prior_primary_proof(self):
        plan=validation.dry_run();validation.apply_plan(plan['record'],plan['sha256']);old=self.index()
        sparse=dict(self.meta);sparse.pop('publication_date_evidence');sparse['publication_date']=None
        candidate={'url':'https://proceedings.mlr.press/v1/paper.html','kind':'paper','title':'SYNTHETIC sparse metadata','metadata':sparse}
        normalization.save_classification(self.cid,self.vid,candidate)
        self.assertEqual('verified_official_publication',self.index()['submission_date_status'])
        self.assertEqual(old['submission_date_evidence'],self.index()['submission_date_evidence'])
        self.assertEqual(old['publication_date'],self.index()['publication_date']);self.assertIsNone(self.index()['first_submitted_at'])

    def test_publisher_reclassification_preserves_known_submission_history_and_conflicts(self):
        candidate={'url':'https://proceedings.mlr.press/v1/paper.html','kind':'paper','title':'SYNTHETIC linked publisher record','metadata':self.meta}
        for status in ('verified_v1_history','date_conflict_needs_review'):
            with self.subTest(status=status):
                store.one("""UPDATE paper_index_state SET first_submitted_at='2025-01-01',index_date='2025-01-01',
                  date_basis='arxiv_first_submission',submission_date_status=%s,
                  submission_date_evidence='{"source_url":"https://oaipmh.arxiv.org/oai?SYNTHETIC","synthetic":true}'
                  WHERE candidate_id=%s RETURNING candidate_id""",(status,self.cid))
                before=self.index();normalization.save_classification(self.cid,self.vid,candidate);after=self.index()
                for field in ('first_submitted_at','index_date','publication_date','submission_date_status','submission_date_evidence'):
                    self.assertEqual(before[field],after[field],field)


if __name__=='__main__':unittest.main()
