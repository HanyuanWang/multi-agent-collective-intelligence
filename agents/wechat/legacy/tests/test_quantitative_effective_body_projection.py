"""Current body support is a read-only projection; all fixtures use disposable PostgreSQL."""
import copy,re,sys,unittest,uuid
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_industry_store as store
import wi_research_quality as quality

class EffectiveClaimBodyProjectionPGTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.previous=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=cls.schema
  cls.no_http=ExitStack()
  cls.no_http.enter_context(patch('requests.sessions.Session.request',side_effect=AssertionError('NoHTTP in body projection regression')))
  cls.no_http.enter_context(patch('wi_acquisition.fetch_public',side_effect=AssertionError('NoHTTP in body projection regression')))
  db.migrate()
 @classmethod
 def tearDownClass(cls):
  from psycopg import sql
  try:
   assert re.fullmatch(r'wi_test_[a-f0-9]{32}',cls.schema)
   with db.connection() as c:c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
  finally:db.SCHEMA=cls.previous;cls.no_http.close()
 def fixture(self):
  token=uuid.uuid4().hex;quote='公司2025年营业收入为100亿元人民币，统计口径为年度合并财务报表，属于公司已经公开披露的经营数据。'
  doc={'url':'https://synthetic.example.test/body-projection/'+token,'title':'Synthetic isolated AI企业年度研究数据','publisher':'Synthetic fixture only','source_kind':'official','analysis_allowed':True,'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL','paragraphs':[{'id':'p1','text':quote}],'markdown':quote+token}
  a=db.save_article(doc);item=store._article_input(a,{'text_complete':True,'quality_level':3})
  with db.connection() as c:d=store.index_item(item,c)
  o=db.one("SELECT * FROM research_observations WHERE document_id=%s AND data ? 'raw_value' LIMIT 1",(d['id'],));self.assertIsNotNone(o)
  rid=quality.ensure_claim(o['id']);return a,d,o,rid
 def change_document(self,d,body,metadata=False):
  with db.connection() as c:c.execute('UPDATE research_documents SET body_complete=%s,metadata_only=%s WHERE id=%s',(body,metadata,d['id']))
 def snapshot(self,a,o,rid):
  return {'article':db.one('SELECT * FROM articles WHERE id=%s',(a['id'],)),'version':db.one('SELECT * FROM article_versions WHERE article_id=%s AND version=%s',(a['id'],a['version'])),'observation':db.one('SELECT * FROM research_observations WHERE id=%s',(o['id'],)),'claim':db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,))}
 def test_true_complete_body_remains_visible_in_list_detail_and_filter(self):
  a,d,o,rid=self.fixture();before=self.snapshot(a,o,rid);detail=quality.claim_detail(rid);listed=quality.claims(document_id=d['id'],body_complete=True)
  self.assertTrue(detail['body_complete']);self.assertTrue(detail['original_cached_body_complete']);self.assertEqual(detail['body_support_status'],'BODY_SUPPORTED')
  self.assertEqual(listed['total'],1);self.assertEqual(listed['items'][0]['research_id'],rid);self.assertEqual(quality.claims(document_id=d['id'],body_complete=False)['total'],0);self.assertEqual(self.snapshot(a,o,rid),before)
 def test_downgraded_document_is_candidate_and_false_filter_without_losing_history(self):
  a,d,o,rid=self.fixture();before=self.snapshot(a,o,rid);self.change_document(d,False);detail=quality.claim_detail(rid)
  self.assertFalse(detail['body_complete']);self.assertTrue(detail['original_cached_body_complete']);self.assertEqual(detail['body_support_status'],'INCOMPLETE_BODY_CANDIDATE')
  self.assertEqual(quality.claims(document_id=d['id'],body_complete=True)['total'],0);candidates=quality.claims(document_id=d['id'],body_complete=False)
  self.assertEqual(candidates['total'],1);self.assertFalse(candidates['items'][0]['body_complete']);self.assertEqual(quality.claims(document_id=d['id'])['total'],1);self.assertEqual(self.snapshot(a,o,rid),before)
 def test_metadata_only_veto_even_if_document_and_cached_flags_are_true(self):
  a,d,o,rid=self.fixture();self.change_document(d,True,True)
  detail=quality.claim_detail(rid);self.assertFalse(detail['body_complete']);self.assertTrue(detail['original_cached_body_complete']);self.assertEqual(quality.claims(document_id=d['id'],body_complete=True)['total'],0)
  self.assertEqual(quality.claims(document_id=d['id'],body_complete=False)['total'],1)
 def test_false_historical_claim_cache_cannot_be_upgraded_by_document_flag(self):
  a,d,o,rid=self.fixture()
  with db.connection() as c:c.execute('UPDATE rq_claims SET body_complete=false WHERE research_id=%s',(rid,))
  detail=quality.claim_detail(rid);self.assertFalse(detail['body_complete']);self.assertFalse(detail['original_cached_body_complete']);self.assertEqual(quality.claims(document_id=d['id'],body_complete=True)['total'],0)
  self.assertTrue(db.one('SELECT body_complete FROM research_documents WHERE id=%s',(d['id'],))['body_complete'])
 def test_raw_claim_view_fallback_reads_document_flags_without_mutating_input(self):
  a,d,o,rid=self.fixture();raw=db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,));saved=copy.deepcopy(raw);self.change_document(d,False)
  with db.connection() as c:result=quality._claim_view(raw,c,include_evidence=False)
  self.assertFalse(result['body_complete']);self.assertTrue(result['original_cached_body_complete']);self.assertEqual(raw,saved)
 def test_overview_excludes_stale_primary_from_body_and_confirmed_counts_but_keeps_candidate(self):
  a,d,o,rid=self.fixture()
  with db.connection() as c:c.execute("UPDATE rq_claims SET verification_status='PRIMARY_DISCLOSURE_CONFIRMED',verified_at=now() WHERE research_id=%s",(rid,))
  before_rows=self.snapshot(a,o,rid);before=quality.overview()['quality'];self.change_document(d,False);after=quality.overview()['quality']
  for key in ['body_supported_excerpts','body_supported_knowledge','verified_quantitative','primary_disclosure_quantitative']:self.assertEqual(after[key],before[key]-1,key)
  for key in ['incomplete_body_candidate_excerpts','incomplete_body_quantitative_candidates','unverified_quantitative']:self.assertEqual(after[key],before[key]+1,key)
  self.assertEqual(after['chain_quantitative_records'],before['chain_quantitative_records']);self.assertEqual(self.snapshot(a,o,rid),before_rows)
  self.assertEqual(quality.claim_detail(rid)['verification_status'],'PRIMARY_DISCLOSURE_CONFIRMED')
 def test_overview_independent_technical_counts_require_effective_complete_body(self):
  a,d,o,rid=self.fixture()
  with db.connection() as c:c.execute("UPDATE rq_claims SET verification_status='INDEPENDENTLY_CORROBORATED',research_type='benchmarks',verified_at=now() WHERE research_id=%s",(rid,))
  before_report=quality.overview();before=before_report['quality'];self.change_document(d,True,True);after_report=quality.overview();after=after_report['quality']
  for key in ['body_supported_records','fulltext_article_records']:self.assertEqual(after_report['structure'][key],before_report['structure'][key]-1,key)
  self.assertEqual(after['independently_corroborated_quantitative'],before['independently_corroborated_quantitative']-1);self.assertEqual(after['verified_technical_facts'],before['verified_technical_facts']-1)
  self.assertEqual(db.one('SELECT verification_status FROM rq_claims WHERE research_id=%s',(rid,))['verification_status'],'INDEPENDENTLY_CORROBORATED')
 def test_projection_is_explicit_and_preserves_original_cache_and_all_claim_fields(self):
  self.assertNotIn('SELECT q.*',quality.CLAIM_CURRENT);self.assertNotIn('to_jsonb',quality.CLAIM_CURRENT.lower());self.assertEqual(len(quality._CLAIM_COLUMNS),18)
  a,d,o,rid=self.fixture();raw=db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,));detail=quality.claim_detail(rid)
  for key in quality._CLAIM_COLUMNS:self.assertEqual(detail[key],raw[key],key)
  self.assertEqual(detail['original_cached_body_complete'],raw['body_complete'])
if __name__=='__main__':unittest.main()
