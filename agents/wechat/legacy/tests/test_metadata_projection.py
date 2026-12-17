import unittest,json,sys,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_industry_store as store
import wi_metadata_projection as correction
class MetadataProjectionTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.previous=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=cls.schema;db.migrate()
  cls.folder=ROOT/'runtime'/'isolated-metadata-tests'/cls.schema;cls.folder.mkdir(parents=True)
 @classmethod
 def tearDownClass(cls):
  from psycopg import sql
  with db.connection() as c:c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
  db.SCHEMA=cls.previous
 def setup_article(self):
  tag=uuid.uuid4().hex
  paragraphs=[{'id':'p1','text':'研究员 · 2024年04月10日 14:10'},{'id':'p2','text':'大模型推理优化比较研究：量化减少显存，但可能降低模型精度。技术路线应结合数据、精度和成本比较。'+tag}]
  doc={'url':'https://example.test/research/'+tag,'title':'大模型推理优化技术路线研究 '+tag,'publisher':'Isolated Lab','published_at':'2026-11-10','source_kind':'official',
       'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL','analysis_allowed':True,'paragraphs':paragraphs,'markdown':'\n\n'.join(p['text'] for p in paragraphs)}
  a=db.save_article(doc)
  with db.connection() as c:d=store.index_item(store._article_input(a,{'text_complete':True,'quality_level':3}),c)
  record={'article_id':a['id'],'article_version':a['version'],'content_hash':a['content_hash'],'article_document_sha256':store.digest(a['document']),
    'new_values':{'published_at':'2024-04-10'},'evidence':{'source_url':a['url'],'paragraph_id':'p1','exact_quote':paragraphs[0]['text']},
    'reason':'Isolated fixture explicit original header differs from derived metadata.'}
  return a,d,record
 def packet(self,record):
  p=self.folder/(uuid.uuid4().hex+'.json');p.write_text(json.dumps({'records':[record]},ensure_ascii=False),'utf-8');return p
 def test_preflight_does_not_change_metadata_or_audit_rows(self):
  a,d,r=self.setup_article();result=correction.apply_packet(self.packet(r),self.folder)
  self.assertEqual(result['status'],'READY')
  self.assertEqual(db.one('SELECT published_at FROM articles WHERE id=%s',(a['id'],))['published_at'],'2026-11-10')
 def test_execute_preserves_raw_versions_and_updates_current_projection(self):
  a,d,r=self.setup_article();before=db.rows('SELECT * FROM article_versions WHERE article_id=%s',(a['id'],))
  p=self.packet(r);result=correction.apply_packet(p,self.folder,True)
  self.assertEqual(result['status'],'APPLIED')
  after=db.one('SELECT * FROM articles WHERE id=%s',(a['id'],))
  self.assertEqual(after['published_at'],'2024-04-10')
  for k in ('version','content_hash','document'):self.assertEqual(a[k],after[k])
  self.assertEqual(db.rows('SELECT * FROM article_versions WHERE article_id=%s',(a['id'],)),before)
  self.assertEqual(db.one('SELECT published_at FROM research_documents WHERE id=%s',(d['id'],))['published_at'],'2024-04-10')
  replay=correction.apply_packet(p,self.folder,True);self.assertEqual(replay['status'],'IDEMPOTENT_REPLAY');self.assertEqual(replay['changes_applied'],0)
 def test_invented_date_not_present_in_evidence_is_rejected(self):
  a,d,r=self.setup_article();r['new_values']['published_at']='2025-01-01'
  with self.assertRaisesRegex(ValueError,'absent'):correction.apply_packet(self.packet(r),self.folder,True)
  self.assertEqual(db.one('SELECT published_at FROM articles WHERE id=%s',(a['id'],))['published_at'],'2026-11-10')
 def test_wrong_version_hash_or_paragraph_rejected(self):
  for key,value in [('article_version',999),('article_document_sha256','0'*64)]:
   a,d,r=self.setup_article();r[key]=value
   with self.assertRaises(ValueError):correction.apply_packet(self.packet(r),self.folder,True)
  a,d,r=self.setup_article();r['evidence']['paragraph_id']='missing'
  with self.assertRaises(ValueError):correction.apply_packet(self.packet(r),self.folder,True)
 def test_cross_article_url_cannot_supply_date(self):
  a,d,r=self.setup_article();r['evidence']['source_url']='https://example.test/another'
  with self.assertRaisesRegex(ValueError,'actual article URL'):correction.apply_packet(self.packet(r),self.folder,True)
if __name__=='__main__':unittest.main()

