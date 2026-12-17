"""HTML table provenance regressions; synthetic records only in isolated PG schemas."""
import copy,json,sys,unittest,uuid
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_channels as channels
import wi_industry_store as store
import wi_research_quality as quality
import wi_quantitative_transport as native
import wi_quantitative_table_proof as tables

HTML_TABLE='<table><thead><tr><th rowspan="2">Metric</th><th colspan="2">Models</th></tr><tr><th>Model A</th><th>Model B</th></tr></thead><tbody><tr><th>AceBench</th><td>76.5</td><td>80.1</td></tr><tr><th>LiveCode</th><td>53.7</td><td>44.7</td></tr></tbody></table>'

class TableParserTests(unittest.TestCase):
 def test_headers_and_spans_preserved(self):
  d=tables.parse_tables(HTML_TABLE.encode(),'https://synthetic.example.test/');t=d['tables'][0]
  self.assertEqual(t['grid'][0][0],t['grid'][1][0]);self.assertEqual(t['grid'][0][1],t['grid'][0][2]);self.assertEqual(t['rows'][2]['cells'][1]['text'],'76.5');self.assertEqual(t['rows'][2]['cells'][2]['text'],'80.1')
  for row in t['rows']:
   self.assertEqual(d['text'][row['text_start']:row['text_end']],row['text'])
   for cell in row['cells']:self.assertEqual(d['text'][cell['text_start']:cell['text_end']],cell['text'])
 def test_no_script_numbers_as_cells(self):
  d=tables.parse_tables(b'<table><tr><td>5<script>999</script></td></tr></table>','https://synthetic.example.test/');self.assertEqual(d['tables'][0]['rows'][0]['cells'][0]['text'],'5')
 def test_empty_or_excessive_span_rejected(self):
  for b in [b'<p>No actual table</p>',b'<table><tr><td rowspan="99999999">5</td></tr></table>',b'<table><tr><td rowspan="1000" colspan="1000">5</td></tr></table>']:
   with self.assertRaises(ValueError):tables.parse_tables(b,'https://synthetic.example.test/')
 def test_nested_tables_are_separate_without_duplicated_rows(self):
  d=tables.parse_tables(b'<table><tr><td>Outer<table><tr><td>Inner</td></tr></table></td></tr></table>','https://synthetic.example.test/');self.assertEqual(len(d['tables']),2);self.assertEqual(len(d['tables'][0]['rows']),1)

class TableProofPGTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.previous=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=cls.schema;db.migrate();channels.ensure_channels();cls.out=ROOT/'acceptance/quantitative-all-5138-20261106/tests'/cls.schema;cls.out.mkdir(parents=True)
 @classmethod
 def tearDownClass(cls):
  from psycopg import sql
  with db.connection() as c:c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
  db.SCHEMA=cls.previous
 def fixture(self,archive=False):
  slug=uuid.uuid4().hex;url='https://synthetic.example.test/'+slug
  text='Synthetic Company '+slug+' reported AI revenue of 100 million dollars in 2025 on a consolidated financial basis.'
  body=('<html><head><title>Isolated table proof test</title></head><body><main><p>'+text+'</p>'+HTML_TABLE+'<table><thead><tr><th>Metric</th><th>Value</th><th>Period</th></tr></thead><tbody><tr><th>Annual AI revenue</th><td>100 million</td><td>2025</td></tr></tbody></table></main></body></html>').encode();path=ROOT/'runtime/public-responses'/(native.sha(body)+'.html');path.parent.mkdir(exist_ok=True);path.write_bytes(body)
  doc={'url':url,'title':'Synthetic isolated AI source','publisher':'Isolated Fixture','source_kind':'official','analysis_allowed':True,'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL','collected_at':'2025-07-01T00:00:00+00:00','paragraphs':[{'id':'p1','text':text}],'markdown':text,'metadata':{'provider':'public_url','http_status':200,'content_type':'text/html; charset=utf-8','content_storage_allowed':True,'public_response_path':str(path),'response_sha256':native.sha(body),'public_response_archive_scope':'public_html_without_session_credentials; not_fulltext_success'}}
  a=db.save_article(doc)
  with db.connection() as c:d=store.index_item(store._article_input(a,{'text_complete':True,'quality_level':3}),c)
  obs=db.one("SELECT * FROM research_observations WHERE document_id=%s AND data ? 'raw_value' ORDER BY id LIMIT 1",(d['id'],));rid=quality.ensure_claim(obs['id']);claim=db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,));n=db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,));snap={**claim,'value':n['value'],'article_version':a['version']};run='synthetic-table-'+slug;f=self.out/(slug+'.json');f.write_text(native.json_text({'cohort_id':run,'total':1,'ids_sha256':native.sha(rid),'items':[snap]}),'utf-8');native.seed_cohort(f);task=native.claim_task(run)
  if archive:r=native.capture_archive(task,a['id'],a['version'])
  else:
   def fetch(url,*,admission_check=None,**kwargs):
    admission_check(url);return {'url':url,'body':body,'text':body.decode(),'content_type':'text/html; charset=utf-8','status_code':200,'headers':{'content-type':'text/html'},'transport_kind':'validated_public_http'}
   with patch.object(native.acquisition,'fetch_public',fetch):r=native.capture_http(task)
  self.assertEqual(r['state'],'READ');result=tables.create_table_proof(r['receipt_id']);s=tables.source_for_packet(result['proof_id'],'original_research_report','Isolated Table Publisher');e=tables.table_evidence(s,0,2,1,reason='Synthetic original cell and full table header coordinate test',relation='SUPPORTS')
  return {'result':result,'s':s,'e':e,'native_receipt':r['receipt_id'],'run':run,'research_id':rid,'observation_id':obs['id']}
 def test_zero_network_and_old_receipt_unchanged(self):
  f=self.fixture();before=db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(f['native_receipt'],));counts=db.one('SELECT count(*) n FROM channel_events')['n']
  with patch.object(native.acquisition,'fetch_public',side_effect=AssertionError('derived read must not send HTTP')),patch.object(native.channels,'consume_request',side_effect=AssertionError('must not consume quota')):
   proof=tables.validate_table_source(f['s'],f['e']);r=tables.create_table_proof(f['native_receipt'])
  self.assertEqual(proof['network_requests'],0);self.assertFalse(proof['fact_verified']);self.assertTrue(r['idempotent_replay']);self.assertEqual(before,db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(f['native_receipt'],)));self.assertEqual(counts,db.one('SELECT count(*) n FROM channel_events')['n'])
 def test_archive_preserves_original_capture_date(self):
  f=self.fixture(True);self.assertIn('2025-07-01',f['s']['fetched_at']);p=tables.validate_table_source(f['s'],f['e']);self.assertEqual(p['parent_capture_mode'],'IMMUTABLE_PUBLIC_ARCHIVE')
 def test_wrong_source_url_rejected(self):
  f=self.fixture();s={**f['s'],'url':'https://other.example.test/'}
  with self.assertRaisesRegex(ValueError,'URL'):tables.validate_table_source(s,f['e'])
 def test_source_text_substitution_rejected(self):
  f=self.fixture();s={**f['s'],'text':f['s']['text'].replace('76.5','99.9')}
  with self.assertRaisesRegex(ValueError,'substitution'):tables.validate_table_source(s,f['e'])
 def test_wrong_parent_explicit_rejected(self):
  f=self.fixture();s={**f['s'],'parent_receipt_id':'wrong'}
  with self.assertRaisesRegex(ValueError,'parent receipt'):tables.validate_table_source(s,f['e'])
 def test_wrong_cell_or_wrong_row_rejected(self):
  f=self.fixture();e=copy.deepcopy(f['e']);e['location']['column_index']=2
  with self.assertRaises(ValueError):tables.validate_table_source(f['s'],e)
  e=copy.deepcopy(f['e']);e['location']['row_index']=3
  with self.assertRaises(ValueError):tables.validate_table_source(f['s'],e)
 def test_no_location_or_invented_quote_rejected(self):
  f=self.fixture();e={k:v for k,v in f['e'].items() if k!='location'}
  with self.assertRaisesRegex(ValueError,'location'):tables.validate_table_source(f['s'],e)
  e={**f['e'],'quote':'99.9'}
  with self.assertRaisesRegex(ValueError,'quote'):tables.validate_table_source(f['s'],e)
 def test_relabel_new_http_or_new_time_rejected(self):
  f=self.fixture()
  for changes in [{'capture_mode':'NEW_HTTP'},{'request_sent':True},{'network_requests':1},{'fetched_at':'2026-11-06T00:00:00+00:00'}]:
   with self.assertRaises(ValueError):tables.validate_table_source({**f['s'],**changes},f['e'])
 def test_envelope_tampering_rejected(self):
  f=self.fixture();p=Path(f['s']['raw_path']);old=p.read_bytes()
  try:
   p.write_bytes(old+b'changed')
   with self.assertRaisesRegex(ValueError,'SHA'):tables.validate_table_source(f['s'],f['e'])
  finally:p.write_bytes(old)
 def test_parent_body_tampering_rejected(self):
  f=self.fixture();r=db.one('SELECT body_path FROM qv_http_receipts WHERE receipt_id=%s',(f['native_receipt'],));p=Path(r['body_path']);old=p.read_bytes()
  try:
   p.write_bytes(old.replace(b'76.5',b'99.9'))
   with self.assertRaisesRegex(ValueError,'SHA'):tables.validate_table_source(f['s'],f['e'])
  finally:p.write_bytes(old)
 def test_persisted_source_shape_resolves_binding(self):
  f=self.fixture();s={k:v for k,v in f['s'].items() if k not in ['table_proof_id','parent_receipt_id','capture_mode','network_requests','request_sent']};p=tables.validate_table_source(s,f['e']);self.assertEqual(p['table_proof_id'],f['result']['proof_id'])
  s['table_proof_id']='incorrect-explicit-proof'
  with self.assertRaisesRegex(ValueError,'app-owned'):tables.validate_table_source(s,f['e'])
 def test_document_inventory_check_does_not_admit_unlocated_quote(self):
  f=self.fixture();p=tables.validate_table_document(f['s']);self.assertTrue(p['document_binding_validated']);self.assertFalse(p['quote_location_validated'])
  with self.assertRaisesRegex(ValueError,'location'):tables.validate_table_source(f['s'],{'quote':f['s']['text']})
 def test_leading_empty_table_preserves_idempotence(self):
  doc=tables.parse_tables(('<table></table>'+HTML_TABLE).encode(),'https://synthetic.example.test/');self.assertEqual(doc['tables'][0]['row_count'],0);self.assertEqual(len(doc['tables']),2)
 def importable_case(self,f):
  s={**f['s'],'source_type':'official_financial'};e=tables.table_evidence(s,1,1,1,reason='Actual isolated reported annual revenue row, its period and header agree with original synthetic observation',relation='SUPPORTS');q=db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(f['research_id'],));obs=db.one('SELECT * FROM research_observations WHERE id=%s',(f['observation_id'],))
  return {'observation_id':f['observation_id'],'cohort':'commercialization','outcome':'PRIMARY_DISCLOSURE_CONFIRMED','conclusion':'Isolated integration test of real table coordinates through importer and corpus quality gates','comparison':{'scope_compatible':True,'reason':'Synthetic consolidated AI annual revenue and explicit 2025 period match in row and original sentence'},'quantitative':{'metric_type':'revenue_arr_profit','value':q['value'],'unit':q['unit'],'currency':None,'statistical_year':2025,'geography':None,'research_object':'Synthetic isolated company consolidated AI revenue for 2025','source_expression':obs['quote'],'source_urls':[s['url']],'measurement_basis':'Synthetic table Value=100 million and Period=2025; isolated test, never a user record','is_estimate':False},'external_evidence':[e],'corrections':[]}
 def test_import_and_persisted_corpus_source_evidence_stay_active(self):
  f=self.fixture();case=self.importable_case(f);path=self.out/(uuid.uuid4().hex+'-packet.json');path.write_text(json.dumps({'schema_version':quality.VERSION,'cases':[case]}),'utf-8');receipt=quality.import_packet(path);cid=receipt['case_ids'][0]
  e=db.one('SELECT * FROM rq_external_evidence WHERE case_id=%s',(cid,));source=db.one('SELECT * FROM rq_sources WHERE id=%s',(e['source_id'],));loc=json.loads(e['location']);self.assertIsInstance(loc,dict)
  persisted={**source,'text':source['source_text']};self.assertNotIn('table_proof_id',persisted);self.assertNotIn('parent_receipt_id',persisted);proof=quality._source_proof(persisted,{**e,'location':loc});self.assertEqual(proof['method'],tables.METHOD)
  for kind,rid in [('CASE',cid),('EXTERNAL_SOURCE',source['id']),('EXTERNAL_EVIDENCE',e['id']),('CLAIM',f['research_id']),('QUANTITY',f['research_id'])]:
   state=db.one('SELECT quality_status,reason_code FROM corpus_record_state WHERE record_type=%s AND record_id=%s',(kind,rid));self.assertEqual(state['quality_status'],'ACTIVE',(kind,state))
 def test_import_rejects_missing_or_false_coordinates_before_writes(self):
  f=self.fixture();before=db.one('SELECT count(*) n FROM rq_cases')['n']
  for bad in ['missing','wrong']:
   c=self.importable_case(f)
   if bad=='missing':c['external_evidence'][0].pop('location')
   else:c['external_evidence'][0]['location']['column_index']=2
   path=self.out/(uuid.uuid4().hex+'-bad.json');path.write_text(json.dumps({'schema_version':quality.VERSION,'cases':[c]}),'utf-8')
   with self.assertRaises(ValueError):quality.import_packet(path)
   self.assertEqual(db.one('SELECT count(*) n FROM rq_cases')['n'],before)
 def test_missing_or_failed_parent_cannot_derive(self):
  with self.assertRaisesRegex(ValueError,'completed native READ'):tables.create_table_proof('nonexistent')
  f=self.fixture()
  with db.connection() as c:c.execute("UPDATE qv_http_receipts SET state='READ_FAILED' WHERE receipt_id=%s",(f['native_receipt'],))
  with self.assertRaisesRegex(ValueError,'completed native READ'):tables.validate_table_source(f['s'],f['e'])
 def test_recompute_not_just_self_declared_derived_envelope(self):
  f=self.fixture();p=Path(f['s']['raw_path']);old=p.read_bytes();e=json.loads(old);e['document']['tables'][0]['rows'][2]['cells'][1]['text']='99.9';new=native.json_text(e).encode();p.write_bytes(new)
  try:
   with db.connection() as c:c.execute('UPDATE qv_html_table_proofs SET envelope_sha256=%s WHERE proof_id=%s',(native.sha(new),f['result']['proof_id']))
   s={**f['s'],'raw_sha256':native.sha(new)}
   with self.assertRaisesRegex(ValueError,'recomputed'):tables.validate_table_source(s,f['e'])
  finally:p.write_bytes(old)
if __name__=='__main__':unittest.main()
