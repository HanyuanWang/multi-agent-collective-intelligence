"""Synthetic 36kr metadata boundaries; body semantics must remain unchanged."""
import sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from wi_acquisition import parse_document

class Current36krDateTests(unittest.TestCase):
 def page(self,date='2024年04月10日 14:10',canonical='https://www.36kr.com/p/123456',extra='',duplicate=False):
  header=f'<h1 class="article-title">Synthetic AI article</h1><div class="article-title-icon"><span class="item-time">·{date}</span></div>'
  return f'<html><head><meta name="og:url" content="{canonical}"><meta property="article:published_time" content="2026-11-10T10:58:58+08:00"><meta property="og:title" content="Synthetic AI article"></head><body>{extra}<div class="article-content"><div class="article-wrapper"><div>{header}</div><div><p>First actual article paragraph.</p><p>Second actual article paragraph.</p></div></div>{header if duplicate else ""}</div></body></html>'
 def parse(self,html,url='https://www.36kr.com/p/123456'):
  return parse_document(html,url,source_kind='public_republication')
 def test_visible_current_header_overrides_harvest_clock(self):
  row=self.parse(self.page());self.assertEqual(row['published_at'],'2024-04-10')
  proof=row['metadata']['published_at_evidence'];self.assertEqual(proof['time_literal'],'14:10:00')
  self.assertEqual(proof['previous_head_meta'],'2026-11-10T10:58:58+08:00')
 def test_recommendation_date_cannot_replace_current_header(self):
  extra='<aside class="recommend"><h1>Other article</h1><span class="item-time">2026年11月11日 12:10</span></aside>'
  self.assertEqual(self.parse(self.page(extra=extra))['published_at'],'2024-04-10')
 def test_canonical_identity_mismatch_is_rejected(self):
  row=self.parse(self.page(canonical='https://www.36kr.com/p/777777'))
  self.assertEqual(row['published_at'],'2026-11-10T10:58:58+08:00')
  self.assertNotIn('published_at_evidence',row['metadata'])
 def test_other_host_and_nonarticle_routes_not_rewritten(self):
  for url in ('https://example.test/p/123456','https://www.36kr.com/search'):
   self.assertEqual(self.parse(self.page(),url)['published_at'],'2026-11-10T10:58:58+08:00')
 def test_invalid_header_date_does_not_invent_date(self):
  self.assertEqual(self.parse(self.page(date='2024年02月31日 14:10'))['published_at'],'2026-11-10T10:58:58+08:00')
 def test_multiple_current_wrappers_are_ambiguous(self):
  html=self.page().replace('</body>','<div class="article-wrapper"><h1 class="article-title">Two</h1><div class="article-title-icon"><span class="item-time">2023年01月01日 01:01</span></div></div></body>')
  # The other wrapper outside the selected body is irrelevant.
  self.assertEqual(self.parse(html)['published_at'],'2024-04-10')
 def test_date_change_does_not_modify_body_hash_or_paragraphs(self):
  from unittest.mock import patch
  original=self.page()
  with patch('wi_acquisition._36kr_publication_header',return_value={}):before=self.parse(original)
  after=self.parse(original)
  for key in ('markdown','paragraphs','content_hash','analysis_allowed','integrity_status','html'):
   self.assertEqual(before[key],after[key],key)

 def test_ad_host_and_same_article_root_canonical_are_allowed(self):
  html=self.page(date='2026年09月07日 14:42',canonical='https://ad.36kr.com/p/123456')
  html=html.replace('</head>','<link rel="canonical" href="https://36kr.com/p/123456"></head>')
  row=self.parse(html,'https://ad.36kr.com/p/123456')
  self.assertEqual(row['published_at'],'2026-09-07')
  self.assertEqual(row['metadata']['published_at_evidence']['current_article_url'],'https://ad.36kr.com/p/123456')
 def test_ad_host_requires_same_article_identity(self):
  html=self.page(canonical='https://ad.36kr.com/p/123456')
  html=html.replace('</head>','<link rel="canonical" href="https://36kr.com/p/888888"></head>')
  self.assertEqual(self.parse(html,'https://ad.36kr.com/p/123456')['published_at'],'2026-11-10T10:58:58+08:00')
 def test_unknown_subdomains_are_not_publisher_aliases(self):
  for domain in ('www.ad.36kr.com','evil.36kr.com','ad.36kr.com.example.test'):
   url=f'https://{domain}/p/123456'
   self.assertEqual(self.parse(self.page(canonical=url),url)['published_at'],'2026-11-10T10:58:58+08:00')

if __name__=='__main__':unittest.main()
