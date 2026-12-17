# Synthetic selected-publication catalog; no claim of real institution completeness.
import hashlib,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from rt_agent import deepmind_publication_catalog as d


def response(records,page=1,total=3,last=2):
    body='<main><h1>Publications</h1><div class="section-title__description">Explore a selection of our recent research on AI.</div><p class="publication-count__text">'+str(total)+' publications</p><ul>'
    for identifier,day in records:
        body+='<li class="list-group__item"><a class="list-group__link" href="https://deepmind.google/research/publications/'+str(identifier)+'/"><span class="list-group__date">'+day+'</span><span class="list-group__description">SYNTHETIC paper '+str(identifier)+'</span></a></li>'
    body+='</ul>'
    if page!=last:body+='<a href="/research/publications/page/'+str(last)+'/">Page '+str(last)+'</a>'
    body+='</main>';raw=body.encode()
    return {'url':d.endpoint(page),'body':raw,'raw_sha256':hashlib.sha256(raw).hexdigest(),'raw_path':'SYNTHETIC/raw/catalog','fetched_at':'2026-11-04T00:00:00Z'}


class DeepMindCatalogTests(unittest.TestCase):
    def test_exact_source_count_dates_and_selected_catalog_boundary(self):
        first=d.parse(response([(1,'3 November 2024'),(2,'2 November 2026')]),'2024-11-03','2026-11-02')
        self.assertEqual(3,first['coverage']['source_total']);self.assertEqual(2,len(first['candidates']));self.assertFalse(first['exhausted'])
        self.assertFalse(first['coverage']['all_unlisted_organization_works_verified'])
        self.assertTrue(all(c['metadata']['first_submitted_at'] is None for c in first['candidates']))
        second=d.parse(response([(3,'2 November 2024')],page=2),'2024-11-03','2026-11-02',first['cursor'])
        self.assertTrue(second['exhausted']);self.assertFalse(second['candidates']);self.assertEqual(['deepmind:3'],second['source_ids'])
        self.assertEqual('2024-11-02',second['coverage']['excluded_by_explicit_source_publication_day'][0]['publication_date'])

    def test_partial_or_duplicate_or_unparseable_source_entries_never_pass(self):
        for records,total in (([(1,'3 November 2024')],3),([(1,'3 November 2024'),(1,'4 November 2024')],3),([(1,'November 2024'),(2,'5 November 2024')],3)):
            with self.subTest(records=records),self.assertRaises(ValueError):d.parse(response(records,total=total),'2024-11-03','2026-11-02')

    def test_foreign_host_and_missing_count_scope_never_pass(self):
        r=response([(1,'3 November 2024'),(2,'5 November 2024')]);r['url']='https://other.example/research/publications/'
        with self.assertRaises(ValueError):d.parse(r,'2024-11-03','2026-11-02')
        r=response([(1,'3 November 2024'),(2,'5 November 2024')]);r['body']=r['body'].replace(b'publication-count__text',b'unknown-count')
        with self.assertRaises(ValueError):d.parse(r,'2024-11-03','2026-11-02')

    def test_changed_source_reference_cannot_silently_complete(self):
        cursor={'page':2,'page_size':2,'source_total':3,'source_max_page':2}
        with self.assertRaises(d.acquisition.AcquisitionError) as error:d.parse(response([(3,'3 November 2024'),(4,'4 November 2024')],page=2,total=4),'2024-11-03','2026-11-02',cursor)
        self.assertEqual('catalog_reference_changed',error.exception.code)


    def test_explicit_snapshot_reuses_original_time_and_primary_bytes_without_network(self):
        from unittest.mock import patch
        from pathlib import Path
        import tempfile
        base=ROOT/'data/tmp';base.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='SYNTHETIC-deepmind-',dir=base) as tmp:
            fixture=response([(1,'3 November 2024'),(2,'5 November 2024')]);p=Path(tmp)/'SYNTHETIC-body';p.write_bytes(fixture['body'])
            snapshot={k:v for k,v in fixture.items() if k!='body'};snapshot['raw_path']=str(p);snapshot['wire_source']={'raw_sha256':fixture['raw_sha256'],'raw_path':str(p),'content_encoding':'identity'}
            scope={'frozen_source_snapshots':{d.URL:snapshot}}
            with patch.object(d.acquisition,'allowed_raw_path',return_value=True),patch.object(d.acquisition,'fetch',side_effect=AssertionError('Frozen primary snapshot must not call network')):
                replay=d.acquire(scope,{})
            self.assertEqual(fixture['fetched_at'],replay['fetched_at']);self.assertEqual(fixture['body'],replay['body']);self.assertFalse(replay['new_HTTP_request_performed'])
            self.assertEqual('explicit_frozen_primary_snapshot',replay['source_acquisition_mode'])
            p.write_bytes(b'TAMPERED')
            with patch.object(d.acquisition,'allowed_raw_path',return_value=True),self.assertRaises(ValueError):d.acquire(scope,{})

    def test_missing_snapshot_still_fetches_exact_native_page_and_preserves_real_error(self):
        from unittest.mock import patch
        error=d.acquisition.AcquisitionError('SYNTHETIC reset',code='network_error')
        with patch.object(d.acquisition,'fetch',side_effect=error) as fetch,self.assertRaises(d.acquisition.AcquisitionError) as observed:
            d.acquire({'frozen_source_snapshots':{}},{'page':2})
        self.assertEqual(d.endpoint(2),fetch.call_args.args[0]);self.assertEqual('network_error',observed.exception.code)
        self.assertIn('requested_url='+d.endpoint(2),str(observed.exception))
        for page in (0,True,'1','../../other'):
            with self.subTest(page=page),self.assertRaises(ValueError):d.endpoint(page)


if __name__=='__main__':unittest.main()
