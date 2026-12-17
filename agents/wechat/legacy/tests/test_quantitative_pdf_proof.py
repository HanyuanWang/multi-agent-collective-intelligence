"""Complete-PDF proof guards in isolated PG; reuse a retained real public PDF, no authoring."""
import copy,json,sys,unittest,uuid
from pathlib import Path
from unittest.mock import patch,MagicMock,PropertyMock
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_channels as channels
import wi_quantitative_transport as native
import wi_quantitative_pdf_proof as pdf
import wi_research_quality as quality
from tests import test_quantitative_transport as transport_tests
REAL_PUBLIC_PDF=ROOT/'runtime/quantitative-verification/quantitative-all-5138-20261106/78bb62a366db44d2b7c668dd3e616758/response.body'

class PDFParserGuards(unittest.TestCase):
 def test_all_pages_and_utf8(self):
  body=REAL_PUBLIC_PDF.read_bytes();d=pdf.parse_pdf(body,'https://synthetic.example.test/all-pages')
  self.assertEqual(d['page_count'],6);self.assertEqual(len(d['pages']),6);self.assertTrue(d['all_pages_included']);d['text'].encode('utf-8');self.assertIn('[PDF PAGE 6]',d['text'])
 def test_no_truncation_above_configured_full_document_limit(self):
  fake=MagicMock();fake.needs_pass=False;fake.permissions=pdf.pymupdf.PDF_PERM_COPY;fake.__len__.return_value=pdf.MAX_PAGES+1
  with patch.object(pdf.pymupdf,'open',return_value=fake):
   with self.assertRaisesRegex(ValueError,'never truncate'):pdf.parse_pdf(REAL_PUBLIC_PDF.read_bytes(),'https://synthetic.example.test/over-limit')
 def test_password_rejected(self):
  fake=MagicMock();fake.needs_pass=True
  with patch.object(pdf.pymupdf,'open',return_value=fake):
   with self.assertRaisesRegex(ValueError,'Password'):pdf.parse_pdf(REAL_PUBLIC_PDF.read_bytes(),'https://synthetic.example.test/password')
 def test_public_owner_encryption_with_copy_permission_uses_ordinary_open(self):
  path=ROOT/'runtime/quantitative-verification/quantitative-all-5138-20261106/db4cd02664ea48a09419b5406653f21b/response.body'
  with patch.object(pdf.pymupdf.Document,'authenticate',side_effect=AssertionError('No password/authentication attempt is allowed')):
   d=pdf.parse_pdf(path.read_bytes(),'https://synthetic.example.test/legal-owner-encryption')
  self.assertTrue(d['ordinary_open_without_password']);self.assertTrue(d['copy_permission_allowed']);self.assertEqual(d['permissions_bits'],-1324);self.assertTrue(d['encryption_reference_present']);self.assertEqual(d['page_count'],72)
 def test_copy_prohibited_even_without_user_password_is_rejected(self):
  with patch.object(pdf.pymupdf.Document,'permissions',new_callable=PropertyMock,return_value=0),patch.object(pdf.pymupdf.Document,'authenticate',side_effect=AssertionError('Do not authenticate')):
   with self.assertRaisesRegex(ValueError,'prohibit'):pdf.parse_pdf(REAL_PUBLIC_PDF.read_bytes(),'https://synthetic.example.test/no-copy')
 def test_real_pdf_magic_required(self):
  with self.assertRaisesRegex(ValueError,'not a PDF'):pdf.parse_pdf(b'<html>not a PDF</html>','https://synthetic.example.test/not-pdf')

class PDFProofPGTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.previous=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=cls.schema;db.migrate();channels.ensure_channels();cls.out=ROOT/'acceptance/quantitative-all-5138-20261106/tests'/cls.schema;cls.out.mkdir(parents=True)
 @classmethod
 def tearDownClass(cls):
  from psycopg import sql
  with db.connection() as c:c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
  db.SCHEMA=cls.previous
 def fixture(self,failed=True,derive=True):
  f=transport_tests.QuantitativeTransportPGTests.fixture(self);url=f['url']+'/actual-public-fixture.pdf';task=native.ensure_source_task(f['run'],url,[f['rid']]);claim=native.claim_task(f['run'],task['task_id']);body=REAL_PUBLIC_PDF.read_bytes()
  def fetch(url,*,admission_check=None,**kwargs):
   admission_check(url);return {'url':url,'body':body,'text':'','content_type':'application/pdf','status_code':200,'headers':{'content-type':'application/pdf','content-length':str(len(body))},'transport_kind':'validated_public_http'}
  if failed:
   error=UnicodeEncodeError('utf-8','\ud800',0,1,'isolated test of native PDF parse failure')
   with patch.object(native.acquisition,'fetch_public',fetch),patch.object(native,'parse_body',side_effect=error):r=native.capture_http(claim)
   self.assertEqual(r['state'],'READ_FAILED')
  else:
   with patch.object(native.acquisition,'fetch_public',fetch):r=native.capture_http(claim)
   self.assertEqual(r['state'],'READ')
  f.update({'native_pdf_id':r['receipt_id'],'actual_pdf_body':body})
  if derive:
   proof=pdf.create_pdf_proof(r['receipt_id']);s=pdf.source_for_packet(proof['proof_id'],'original_research_report','Isolated Fixture');e=pdf.pdf_evidence(s,1,reason='Actual full first page of retained real public PDF in isolated schema')
   f.update({'proof':proof,'s':s,'e':e})
  return f
 def test_failed_parent_recovered_zero_network_without_rewriting_failure(self):
  f=self.fixture();old=db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(f['native_pdf_id'],));count=db.one('SELECT count(*) n FROM channel_events')['n']
  with patch.object(native.acquisition,'fetch_public',side_effect=AssertionError('must never send HTTP')),patch.object(native.channels,'consume_request',side_effect=AssertionError('must never consume quota')):
   p=pdf.validate_pdf_source(f['s'],f['e']);replay=pdf.create_pdf_proof(f['native_pdf_id'])
  self.assertEqual(p['parent_native_state_preserved'],'READ_FAILED');self.assertEqual(p['network_requests'],0);self.assertTrue(replay['idempotent_replay']);self.assertEqual(old,db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(f['native_pdf_id'],)));self.assertEqual(count,db.one('SELECT count(*) n FROM channel_events')['n'])
 def test_successful_native_parent_also_binds(self):
  f=self.fixture(False);p=pdf.validate_pdf_source(f['s'],f['e']);self.assertEqual(p['parent_native_state_preserved'],'READ')
 def test_missing_diagnostics_rejected(self):
  f=self.fixture(derive=False);r=db.one('SELECT body_path FROM qv_http_receipts WHERE receipt_id=%s',(f['native_pdf_id'],));p=Path(r['body_path']).with_name('actual-response-diagnostics.json');old=p.read_bytes();p.unlink()
  try:
   with self.assertRaises((FileNotFoundError,ValueError)):pdf.create_pdf_proof(f['native_pdf_id'])
  finally:p.write_bytes(old)
 def test_diagnostics_mismatch_rejected(self):
  f=self.fixture();r=db.one('SELECT body_path FROM qv_http_receipts WHERE receipt_id=%s',(f['native_pdf_id'],));p=Path(r['body_path']).with_name('actual-response-diagnostics.json');old=p.read_bytes();d=json.loads(old);d['http_status']=403;p.write_text(json.dumps(d),'utf-8')
  try:
   with self.assertRaisesRegex(ValueError,'diagnostic'):pdf.validate_pdf_source(f['s'],f['e'])
  finally:p.write_bytes(old)
 def test_bad_status_or_no_actual_request_rejected(self):
  f=self.fixture(derive=False)
  with db.connection() as c:c.execute('UPDATE qv_http_receipts SET request_sent=false WHERE receipt_id=%s',(f['native_pdf_id'],))
  with self.assertRaisesRegex(ValueError,'actual admitted'):pdf.create_pdf_proof(f['native_pdf_id'])
 def test_fake_source_without_db_proof_rejected(self):
  with self.assertRaisesRegex(ValueError,'app-owned'):pdf.validate_pdf_source({'method':pdf.METHOD,'url':'https://synthetic.example.test/'},{'quote':'invented'})
 def test_wrong_url_parent_or_source_text_rejected(self):
  f=self.fixture()
  for delta in [{'url':'https://different.example.test/'},{'parent_receipt_id':'wrong'},{'text':'forged text'}]:
   with self.assertRaises(ValueError):pdf.validate_pdf_source({**f['s'],**delta},f['e'])
 def test_unlocated_or_wrong_page_quote_rejected(self):
  f=self.fixture()
  for e in [{'quote':f['e']['quote']},{**f['e'],'quote':'invented'},copy.deepcopy(f['e'])]:
   if e.get('location') and e.get('quote')==f['e']['quote']:e['location']['pdf_page']=2
   with self.assertRaises(ValueError):pdf.validate_pdf_source(f['s'],e)
 def test_no_new_http_or_fresh_date_relabel(self):
  f=self.fixture()
  for delta in [{'request_sent':True},{'network_requests':1},{'capture_mode':'NEW_HTTP'},{'fetched_at':'2025-01-01T00:00:00+00:00'},{'parent_native_state':'READ'}]:
   with self.assertRaises(ValueError):pdf.validate_pdf_source({**f['s'],**delta},f['e'])
 def test_parent_body_and_envelope_tampering_rejected(self):
  f=self.fixture();r=db.one('SELECT body_path FROM qv_http_receipts WHERE receipt_id=%s',(f['native_pdf_id'],))
  for name in [r['body_path'],f['s']['raw_path']]:
   p=Path(name);old=p.read_bytes()
   try:
    p.write_bytes(old+b'changed')
    with self.assertRaisesRegex(ValueError,'SHA'):pdf.validate_pdf_source(f['s'],f['e'])
   finally:p.write_bytes(old)
 def test_recomputation_rejects_forged_derived_document(self):
  f=self.fixture();p=Path(f['s']['raw_path']);old=p.read_bytes();d=json.loads(old);d['document']['pages'][0]['text']='FORGED';new=native.json_text(d).encode();p.write_bytes(new)
  try:
   with db.connection() as c:c.execute('UPDATE qv_pdf_proofs SET envelope_sha256=%s WHERE proof_id=%s',(native.sha(new),f['proof']['proof_id']))
   with self.assertRaisesRegex(ValueError,'recomputed'):pdf.validate_pdf_source({**f['s'],'raw_sha256':native.sha(new)},f['e'])
  finally:p.write_bytes(old)
 def unverified_context_case(self,f):
  return {'observation_id':f['obs']['id'],'cohort':'commercialization','outcome':'UNVERIFIED','conclusion':'Isolated pipeline test: real retained PDF is context only, not evidence confirming the synthetic original financial claim','comparison':{'scope_compatible':False,'reason':'This synthetic test verifies PDF provenance transport only; it does not certify quantitative fact equivalence'},'external_evidence':[f['e']]}
 def test_import_and_persisted_pdf_corpus_records_stay_active_without_claiming_truth(self):
  f=self.fixture();case=self.unverified_context_case(f);path=self.out/(uuid.uuid4().hex+'-pdf-packet.json');path.write_text(json.dumps({'schema_version':quality.VERSION,'cases':[case]}),'utf-8');receipt=quality.import_packet(path);cid=receipt['case_ids'][0]
  e=db.one('SELECT * FROM rq_external_evidence WHERE case_id=%s',(cid,));source=db.one('SELECT * FROM rq_sources WHERE id=%s',(e['source_id'],));loc=json.loads(e['location']);self.assertIsInstance(loc,dict);persisted={**source,'text':source['source_text']};self.assertNotIn('pdf_proof_id',persisted);self.assertNotIn('parent_receipt_id',persisted);quality._source_proof(persisted,{**e,'location':loc})
  for kind,rid in [('CASE',cid),('EXTERNAL_SOURCE',source['id']),('EXTERNAL_EVIDENCE',e['id']),('CLAIM',f['rid']),('QUANTITY',f['rid'])]:
   state=db.one('SELECT quality_status,reason_code FROM corpus_record_state WHERE record_type=%s AND record_id=%s',(kind,rid));self.assertEqual(state['quality_status'],'ACTIVE',(kind,state))
  self.assertEqual(db.one('SELECT verification_status FROM rq_quantities WHERE research_id=%s',(f['rid'],))['verification_status'],'UNVERIFIED')
 def test_import_missing_or_wrong_page_coordinates_has_zero_case_writes(self):
  f=self.fixture();before=db.one('SELECT count(*) n FROM rq_cases')['n']
  for kind in ['missing','wrong']:
   c=self.unverified_context_case(f);c['outcome']='PRIMARY_DISCLOSURE_CONFIRMED';c['comparison']={'scope_compatible':True,'reason':'Synthetic negative test; coordinate guard must reject before any write'};c['external_evidence'][0]=copy.deepcopy(f['e']);c['external_evidence'][0]['relation']='SUPPORTS'
   if kind=='missing':c['external_evidence'][0].pop('location')
   else:c['external_evidence'][0]['location']['pdf_page']=2
   path=self.out/(uuid.uuid4().hex+'-invalid-pdf-packet.json');path.write_text(json.dumps({'schema_version':quality.VERSION,'cases':[c]}),'utf-8')
   with self.assertRaises(ValueError):quality.import_packet(path)
   self.assertEqual(db.one('SELECT count(*) n FROM rq_cases')['n'],before)
 def test_first_v1_envelope_without_additive_permission_metadata_stays_valid(self):
  f=self.fixture();p=Path(f['s']['raw_path']);d=json.loads(p.read_bytes())
  for key in pdf._PERMISSION_META:d['document'].pop(key,None)
  raw=native.json_text(d).encode();p.write_bytes(raw)
  with db.connection() as c:c.execute('UPDATE qv_pdf_proofs SET envelope_sha256=%s WHERE proof_id=%s',(native.sha(raw),f['proof']['proof_id']))
  source={**f['s'],'raw_sha256':native.sha(raw)};result=pdf.validate_pdf_source(source,f['e']);self.assertFalse(result['fact_verified']);self.assertEqual(result['parent_native_state_preserved'],'READ_FAILED')
  with pdf._LOCK:pdf._CACHE.clear()
  with patch.object(pdf.pymupdf.Document,'permissions',new_callable=PropertyMock,return_value=0):
   with self.assertRaisesRegex(ValueError,'prohibit'):pdf.validate_pdf_source(source,f['e'])
 def test_partial_or_false_permission_metadata_cannot_override_actual_pdf(self):
  f=self.fixture();p=Path(f['s']['raw_path']);d=json.loads(p.read_bytes());d['document']['copy_permission_allowed']=False;raw=native.json_text(d).encode();p.write_bytes(raw)
  with db.connection() as c:c.execute('UPDATE qv_pdf_proofs SET envelope_sha256=%s WHERE proof_id=%s',(native.sha(raw),f['proof']['proof_id']))
  with self.assertRaisesRegex(ValueError,'recomputed'):pdf.validate_pdf_source({**f['s'],'raw_sha256':native.sha(raw)},f['e'])
 def test_persisted_source_can_resolve_unique_proof_and_doc_check_is_not_quote_check(self):
  f=self.fixture();s={k:v for k,v in f['s'].items() if k not in ['pdf_proof_id','parent_receipt_id','parent_native_state','capture_mode','network_requests','request_sent']};p=pdf.validate_pdf_source(s,f['e']);self.assertEqual(p['pdf_proof_id'],f['proof']['proof_id']);d=pdf.validate_pdf_document(s);self.assertFalse(d['quote_location_validated'])
  with self.assertRaises(ValueError):pdf.validate_pdf_source(s,{'quote':s['text']})
if __name__=='__main__':unittest.main()
