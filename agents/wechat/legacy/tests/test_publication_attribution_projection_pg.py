"""Actual PostgreSQL projection checks in a disposable schema; no production fixtures."""
import sys,unittest,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
from wi_source_attribution import attach_sources
class PublicationProjectionPGTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.previous=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=cls.schema;db.migrate()
 @classmethod
 def tearDownClass(cls):
  from psycopg import sql
  assert cls.schema.startswith('wi_test_') and len(cls.schema)==40
  with db.connection() as c:c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
  db.SCHEMA=cls.previous
 def fixture(self,texts):
  url='https://synthetic.example.test/'+uuid.uuid4().hex
  doc={'url':url,'title':'Isolated projection fixture','publisher':'Public media fixture','source_kind':'public_republication','analysis_allowed':True,'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL','paragraphs':[{'id':'p'+str(i+1),'kind':'p','text':t} for i,t in enumerate(texts)],'markdown':'\n\n'.join(texts)}
  article=db.save_article(doc)
  return article,doc
 def resolve(self,a,**extra):
  return attach_sources([{'source_article_id':a['id'],'source_version':a['version'],'url':a['url'],'source_kind':'public_republication','metadata_only':False,**extra}])[0]['source_attribution']
 def test_real_bulk_sql_preserves_header_credit_without_source_verbs(self):
  a,_=self.fixture(['行业研究标题','作者署名','智东西（公众号：zhidxcom）','正文为真实页面样式的隔离测试内容。'])
  r=self.resolve(a);self.assertEqual(r['reported_wechat_account_name'],'智东西');self.assertEqual(r['attribution_status'],'NON_WECHAT');self.assertIsNone(r['account_id']);self.assertEqual(r['attribution_evidence'][0]['location'],'p3')
 def test_immutable_version_is_used_even_after_publisher_changed(self):
  a,d=self.fixture(['行业研究标题','量子位 | 公众号 QbitAI','原版本正文。'])
  changed={**d,'paragraphs':[{'id':'p1','kind':'p','text':'新来源（公众号：NewPublisher）'},{'id':'p2','kind':'p','text':'新正文。'}],'markdown':'新版本'}
  newer=db.save_article(changed);self.assertGreater(newer['version'],a['version']);self.assertEqual(self.resolve(a)['reported_wechat_account_name'],'量子位');self.assertEqual(self.resolve(newer)['reported_wechat_account_name'],'新来源')
 def test_projection_retains_explicit_footer_but_not_snippet_credit(self):
  a,_=self.fixture(['正文']*30+['本文转载自微信公众号：原始研究社'])
  self.assertEqual(self.resolve(a)['reported_wechat_account_name'],'原始研究社');self.assertEqual(self.resolve(a,metadata_only=True)['reported_wechat_account_name'],'')
if __name__=='__main__':unittest.main()

