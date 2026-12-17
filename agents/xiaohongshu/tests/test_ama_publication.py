import ast,datetime,re,unittest
from pathlib import Path
tree=ast.parse((Path(__file__).resolve().parents[1]/'ama_publication.py').read_text(encoding='utf-8'))
ns={'datetime':datetime,'re':re,'TZ':datetime.timezone(datetime.timedelta(hours=8))}
exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='assess'],type_ignores=[]),'<assess>','exec'),ns)
assess=ns['assess'];nid='696879e3000000002202d94d';now=datetime.datetime(2026,11,13,19,12,tzinfo=ns['TZ'])
base={'path':'/explore/'+nid,'note_id':nid,'time':1768454627000,'last_update_time':1768509793000}
class PublicationTests(unittest.TestCase):
 def test_real_edited_display_uses_distinct_publish_timestamp(self):
  out=assess(nid,'编辑于 01-16',base,now);self.assertEqual(out['status'],'PLATFORM_REPORTED_TIMESTAMP');self.assertTrue(out['published_at'].startswith('2026-01-15'));self.assertTrue(out['modified_at'].startswith('2026-01-16'))
 def test_wrong_note(self):self.assertIsNone(assess('x','01-15',base,now)['published_at'])
 def test_future(self):self.assertIsNone(assess(nid,'01-15',{**base,'time':now.timestamp()*1000+86400000},now)['published_at'])
 def test_visible_conflict(self):self.assertIsNone(assess(nid,'2025-01-15',base,now)['published_at'])
 def test_seconds_not_accepted_as_ms(self):self.assertIsNone(assess(nid,'01-15',{**base,'time':1768454627},now)['published_at'])
 def test_dynamic_render_time_not_accepted(self):self.assertIsNone(assess(nid,'01-15',{**base,'time':now.timestamp()*1000,'last_update_time':now.timestamp()*1000},now)['published_at'])
 def test_relative_conflict(self):self.assertIsNone(assess(nid,'4天前',base,now)['published_at'])
 def test_relative_hours_conflict(self):self.assertIsNone(assess(nid,'2小时前',base,now)['published_at'])
 def test_modified_future(self):self.assertIsNone(assess(nid,'编辑于 01-16',{**base,'last_update_time':now.timestamp()*1000+86400000},now)['published_at'])
if __name__=='__main__':unittest.main()
