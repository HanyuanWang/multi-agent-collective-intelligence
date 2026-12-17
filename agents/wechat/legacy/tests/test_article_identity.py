"""Real isolated PostgreSQL regression; no synthetic rows enter the production schema."""
import sys,unittest,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
class ArticleIdentityTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.previous=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=cls.schema;db.migrate()
 @classmethod
 def tearDownClass(cls):
  from psycopg import sql
  with db.connection() as c:c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
  db.SCHEMA=cls.previous
 def make(self,slug,group,complete=False):
  return {'url':'https://example.test/article/'+slug,'title':'Isolation '+group,
          'source_kind':'official','markdown':'正在取这篇稿子… '+group,
          'analysis_allowed':complete,
          'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL' if complete else 'PARTIAL_CONTENT'}
 def test_identical_loading_placeholders_do_not_merge_different_urls(self):
  group=uuid.uuid4().hex
  a=db.save_article(self.make(group+'a',group));b=db.save_article(self.make(group+'b',group))
  self.assertNotEqual(a['id'],b['id'])
  self.assertIsNone(db.one('SELECT * FROM article_aliases WHERE url=%s',(b['url'],)))
 def test_same_url_partial_retry_is_idempotent(self):
  group=uuid.uuid4().hex;doc=self.make(group,group)
  a=db.save_article(doc);b=db.save_article(doc)
  self.assertEqual(a['id'],b['id']);self.assertEqual(a['version'],b['version'])
  self.assertEqual(db.one('SELECT count(*) n FROM article_versions WHERE article_id=%s',(a['id'],))['n'],1)
 def test_genuinely_complete_same_text_keeps_canonical_record_and_alias(self):
  group=uuid.uuid4().hex;a=db.save_article(self.make(group+'a',group,True));b=db.save_article(self.make(group+'b',group,True))
  self.assertEqual(a['id'],b['id'])
  self.assertEqual(db.one('SELECT article_id FROM article_aliases WHERE url=%s',('https://example.test/article/'+group+'b',))['article_id'],a['id'])
 def test_complete_incoming_cannot_reuse_old_partial_candidate(self):
  group=uuid.uuid4().hex
  a=db.save_article(self.make(group+'a',group));b=db.save_article(self.make(group+'b',group,True))
  self.assertNotEqual(a['id'],b['id']);self.assertTrue(b['analysis_allowed'])
 def test_failed_alias_reread_keeps_canonical_body_and_archives_attempt(self):
  group=uuid.uuid4().hex
  first=self.make(group+'a',group,True)
  canonical=db.save_article(first)
  second=self.make(group+'b',group,True)
  db.save_article(second)
  failed={**second,'markdown':'Temporary loading failure','analysis_allowed':False,'integrity_status':'PARTIAL_CONTENT'}
  result=db.save_article(failed)
  self.assertEqual(result['id'],canonical['id'])
  self.assertEqual(result['content_hash'],canonical['content_hash'])
  self.assertEqual(result['version'],canonical['version'])
  self.assertEqual(db.one('SELECT count(*) n FROM articles WHERE id=%s OR url=%s',(canonical['id'],second['url']))['n'],1)
  versions=db.rows('SELECT * FROM article_versions WHERE article_id=%s ORDER BY version',(canonical['id'],))
  self.assertEqual(len(versions),2)
  self.assertEqual(versions[0]['document'],canonical['document'])
  self.assertEqual(versions[1]['document']['url'],second['url'])
  self.assertEqual(versions[1]['document']['integrity_status'],'PARTIAL_CONTENT')
if __name__=='__main__':unittest.main()

