import unittest
from unittest.mock import MagicMock
from .resolutions import proof,merge_project_references
from .rules import screen

class ResolutionSafety(unittest.TestCase):
 def connection(self,content='Official exact disclosure',typ='project_resolution_primary_company'):
  c=MagicMock();c.execute.return_value.fetchone.return_value={'id':'12345678-1234-5678-1234-567812345678','content':content,'source_type':typ,'url':'https://example.test','content_hash':'hash','collected_at':'now'}
  return c
 def test_quote_offsets(self):
  x=proof(self.connection(),'12345678-1234-5678-1234-567812345678','exact disclosure')
  self.assertEqual((x['char_start'],x['char_end']),(9,25))
 def test_invented_quote_rejected(self):
  with self.assertRaises(ValueError):proof(self.connection(),'12345678-1234-5678-1234-567812345678','invented numbers')
 def test_media_rejected(self):
  with self.assertRaises(ValueError):proof(self.connection(typ='media'),'12345678-1234-5678-1234-567812345678','exact disclosure')
 def test_name_only_merge_rejected(self):
  with self.assertRaises(ValueError):merge_project_references('a','b','c','q','e','f',['name'],'reason')
 def test_planned_research_not_achieved_technology(self):
  ev=[{'evidence_id':'1','field_name':'subject','verdict':'VERIFIED'},{'evidence_id':'2','field_name':'research_direction','verdict':'VERIFIED'}]
  self.assertEqual(screen(ev,['世界模型'],True)['category'],'B')
 def test_actual_product_accepted(self):
  ev=[{'evidence_id':'1','field_name':'subject','verdict':'VERIFIED'},{'evidence_id':'2','field_name':'product_name','verdict':'VERIFIED'}]
  self.assertEqual(screen(ev,['机器人'],True)['category'],'A')
 def test_reviewed_company_source_reusable_by_corpus(self):
  from corpus_review import trusted_source,classify_support
  src={'s':{'url':'https://example.test/company','source_type':'project_resolution_primary_company'}}
  self.assertTrue(trusted_source(src['s']))
  check={'verdict':'SUPPORTED','evidence':[{'source_id':'s'}],'reason':'完成融资的官方直接披露'}
  classify_support(check,src,{'value':'完成融资'})
  self.assertEqual(check['verdict'],'SUPPORTED')
 def test_unreviewed_page_is_not_primary(self):
  from corpus_review import trusted_source,classify_support
  src={'s':{'url':'https://example.test/news','source_type':'project_resolution_public_page'}}
  self.assertFalse(trusted_source(src['s']))
  check={'verdict':'SUPPORTED','evidence':[{'source_id':'s'}],'reason':'出现了融资报道'}
  classify_support(check,src,{'value':'完成融资'})
  self.assertEqual(check['verdict'],'REPORT_SUPPORTED')

if __name__=='__main__':unittest.main()
