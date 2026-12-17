"""Offline real-DOM metadata regressions; never fetches or updates an article."""
import hashlib,unittest
from pathlib import Path
from bs4 import BeautifulSoup
from wi_acquisition import parse_document,_article_header_metadata

ROOT=Path(__file__).resolve().parents[1]
FIXTURE=ROOT/'tests/fixtures/jazzyear-article-1877-original.html'
URL='https://www.jazzyear.com/article_info.html?id=1877'

class ArticleHeaderMetadataTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.text=FIXTURE.read_text('utf-8')
 def parse(self,text=None,**options):
  return parse_document(self.text if text is None else text,URL,'official',**options)
 def test_real_response_hash_and_header_values(self):
  self.assertEqual(hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),'ca16f014e7b8c445d8bc165ecc0c6e7c4d07b7cfed45586f96374723a0aba32b')
  row=self.parse()
  self.assertEqual(row['title'],'同样卖超10亿元，优必选和宇树的财务曲线为何反着来？')
  self.assertEqual(row['published_at'],'2026-08-30')
  self.assertEqual(row['author'],'甲子光年')
  self.assertIn('.article-header',row['metadata']['published_at_evidence']['selector'])
 def test_real_body_hash_and_71_paragraphs_unchanged(self):
  row=self.parse()
  self.assertEqual(row['content_hash'],'110d5037fc88edca9c8e40215fdcef8c9f65d838c9ea7b8b202388d4ba5f589e')
  self.assertEqual(len(row['paragraphs']),71)
  self.assertEqual(row['paragraphs'][13]['id'],'p14')
  self.assertEqual(row['paragraphs'][14]['text'],'作者：甲子光年 2026-08-30')
  self.assertEqual(row['paragraphs'][16]['text'],'作者｜周悦')
  self.assertTrue(any(p['text']=='1.优必选开始“摊薄”' for p in row['paragraphs']))
 def test_head_metadata_and_caller_title_keep_precedence(self):
  soup=BeautifulSoup(self.text,'html.parser')
  for prop,content in [('og:title','Explicit OG headline'),('article:published_time','2026-08-31T10:00:00+08:00')]:
   node=soup.new_tag('meta');node['property']=prop;node['content']=content;soup.head.append(node)
  row=self.parse(str(soup))
  self.assertEqual(row['title'],'Explicit OG headline')
  self.assertEqual(row['published_at'],'2026-08-31T10:00:00+08:00')
  self.assertNotIn('title_evidence',row['metadata'])
  self.assertEqual(self.parse(str(soup),title='Caller supplied title')['title'],'Caller supplied title')
 def test_recommendation_dates_never_replace_article_header(self):
  row=self.parse()
  self.assertNotIn(row['published_at'],['2026-10-30','2026-10-28','2026-10-24'])
 def test_ambiguous_headers_do_not_guess(self):
  text='<div class="article-content"><div class="article-header"><div class="title">One</div></div><div class="article-header"><div class="title">Two</div></div><p>Body content.</p></div>'
  soup=BeautifulSoup(text,'html.parser')
  self.assertEqual(_article_header_metadata(soup,soup.select_one('.article-content')),{})
 def test_recommendation_header_excluded(self):
  text='<div class="article-content"><aside><div class="article-header"><div class="title">Wrong</div></div></aside><div class="article-header"><div class="title">Correct headline</div><span class="time">2026-08-30</span></div><p>Body content.</p></div>'
  soup=BeautifulSoup(text,'html.parser')
  result=_article_header_metadata(soup,soup.select_one('.article-content'))
  self.assertEqual(result['title'],'Correct headline')
 def test_wrong_or_body_dates_not_inferred(self):
  for date in ('2026-02-30','2026年中期','As of 2026-08-30'):
   text='<div class="article-content"><div class="article-header"><div class="title">Headline</div><span class="time">'+date+'</span></div><p>Events happened on 2026-01-01.</p></div>'
   soup=BeautifulSoup(text,'html.parser')
   self.assertNotIn('published_at',_article_header_metadata(soup,soup.select_one('.article-content')))
 def test_generic_sibling_post_header_has_same_behavior(self):
  text='<div class="story"><header class="post-header"><h1>Generic story headline</h1><span class="byline">By Ada</span><time datetime="2026-08-30">30 August</time></header><div class="post-content"><p>Article paragraph.</p><h1>1. Section title</h1></div></div>'
  soup=BeautifulSoup(text,'html.parser')
  result=_article_header_metadata(soup,soup.select_one('.post-content'))
  self.assertEqual((result['title'],result['author'],result['published_at']),('Generic story headline','Ada','2026-08-30'))
 def test_navigation_header_is_not_publication_metadata(self):
  text='<div class="article-content"><nav><div class="article-header"><div class="title">Menu headline</div><span class="time">2026-08-30</span></div></nav><p>Body content.</p></div>'
  soup=BeautifulSoup(text,'html.parser')
  self.assertEqual(_article_header_metadata(soup,soup.select_one('.article-content')),{})

if __name__=='__main__':unittest.main()
