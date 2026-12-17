"""Catalog source/DOM agreement and publication-day boundary fixtures."""
import copy,hashlib,json,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from rt_agent import apple_publication_catalog as apple


def post(n,day='2025-01-10'):
    return {'documentId':'SYNTHETIC-id-'+str(n),'slug':'synthetic-paper-'+str(n),'type':'paper','title':'SYNTHETIC paper '+str(n),
      'published':day,'body':'SYNTHETIC abstract, never a full paper.','authorsOrdered':'SYNTHETIC Author A, SYNTHETIC Author B','events':[]}


def response(posts):
    body='<h1>All publications</h1><p>Showing page 1 of 1</p><ul class="article-list">'
    body+=''.join('<li><a href="/research/'+p['slug']+'">'+p['title']+'</a></li>' for p in posts)
    body+='</ul><script id="__NEXT_DATA__" type="application/json">'+json.dumps({'props':{'pageProps':{'title':'Publications','posts':posts}}})+'</script>'
    raw=body.encode();return {'url':apple.URL,'body':raw,'raw_sha256':hashlib.sha256(raw).hexdigest(),
      'raw_path':'SYNTHETIC/raw/catalog','fetched_at':'2026-11-04T00:00:00Z'}


class AppleCatalogTests(unittest.TestCase):
    def test_official_source_denominator_and_exact_boundaries(self):
        posts=[post(1,'2024-11-02'),post(2,'2024-11-03'),post(3,'2026-11-02'),post(4,'2026-11-03')]
        found=apple.parse(response(posts),'2024-11-03','2026-11-02')
        self.assertEqual(4,found['coverage']['source_document_record_count']);self.assertEqual(2,found['coverage']['source_total'])
        self.assertEqual(['apple:SYNTHETIC-id-2','apple:SYNTHETIC-id-3'],found['source_ids'])
        self.assertEqual(2,len(found['coverage']['excluded_by_explicit_source_publication_day']))
        for candidate in found['candidates']:
            self.assertIsNone(candidate['metadata']['first_submitted_at']);self.assertIsNone(candidate['metadata']['arxiv_id'])
            self.assertFalse(candidate['metadata']['fulltext_analyzed'])
            self.assertIn('/published',candidate['metadata']['publication_date_evidence']['locator']['pointer'])

    def test_duplicate_source_identity_or_url_is_never_silently_removed(self):
        for second in (dict(post(2),documentId=post(1)['documentId']),dict(post(2),slug=post(1)['slug'])):
            with self.assertRaises(ValueError):apple.parse(response([post(1),second]),'2024-11-03','2026-11-02')

    def test_missing_dom_record_and_partial_pagination_fail_closed(self):
        r=response([post(1),post(2)])
        r['body']=r['body'].replace(b'<li><a href="/research/synthetic-paper-2">SYNTHETIC paper 2</a></li>',b'')
        with self.assertRaises(ValueError):apple.parse(r,'2024-11-03','2026-11-02')
        r=response([post(1)]);r['body']=r['body'].replace(b'page 1 of 1',b'page 1 of 119')
        with self.assertRaises(ValueError):apple.parse(r,'2024-11-03','2026-11-02')

    def test_invalid_date_nonpaper_or_foreign_host_cannot_pass(self):
        for bad in (dict(post(1),published='2025-02-30'),dict(post(1),type='blog')):
            with self.assertRaises(ValueError):apple.parse(response([bad]),'2024-11-03','2026-11-02')
        r=response([post(1)]);r['url']='https://other.example.org/research/'
        with self.assertRaises(ValueError):apple.parse(r,'2024-11-03','2026-11-02')


if __name__=='__main__':unittest.main()
