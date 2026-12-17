"""Synthetic feed fixtures; live official-source acceptance is recorded separately."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / '.local-deps'), str(ROOT / 'research-technology')]
from rt_agent import arxiv_monitor as monitor
from rt_agent.acquisition import AcquisitionError


def rss(items):
    return ('<?xml version="1.0"?><rss version="2.0" xmlns:arxiv="http://arxiv.org/schemas/atom" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><title>SYNTHETIC TEST</title>'
            + ''.join(items) + '</channel></rss>').encode()


def rss_item(identifier, title='SYNTHETIC TEST method', announce='new'):
    return (f'<item><title>{title}</title><link>https://arxiv.org/abs/{identifier}</link>'
            f'<guid isPermaLink="false">oai:arXiv.org:{identifier}</guid>'
            f'<description><![CDATA[arXiv:{identifier} Announce Type: {announce}\nAbstract: Synthetic &lt;b&gt;abstract&lt;/b&gt;.]]></description>'
            '<category>cs.AI</category><dc:creator>Alpha Researcher, Beta Researcher</dc:creator>'
            '<pubDate>Mon, 02 Nov 2026 00:00:00 -0500</pubDate>'
            f'<arxiv:announce_type>{announce}</arxiv:announce_type></item>')


def atom(entries, total=None):
    total_xml = f'<opensearch:totalResults>{total}</opensearch:totalResults>' if total is not None else ''
    return ('<feed xmlns="http://www.w3.org/2005/Atom" '
            'xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/" '
            'xmlns:arxiv="http://arxiv.org/schemas/atom"><title>SYNTHETIC TEST API</title>'
            + total_xml + ''.join(entries) + '</feed>').encode()


def atom_entry(identifier='2611.00001v2'):
    return (f'<entry><id>https://arxiv.org/abs/{identifier}</id><title>SYNTHETIC TEST Paper</title>'
            '<summary>Synthetic summary only, not fulltext.</summary>'
            '<published>2026-10-01T12:00:00Z</published><updated>2026-11-02T12:00:00Z</updated>'
            '<author><name>Doe, Jane</name><arxiv:affiliation>Explicit Test Institute</arxiv:affiliation></author>'
            '<category term="cs.LG"/><arxiv:doi>10.0000/synthetic</arxiv:doi>'
            '<arxiv:journal_ref>SYNTHETIC journal reference, not verified acceptance</arxiv:journal_ref></entry>')


def response(raw):
    return {'body': raw, 'url': 'https://rss.arxiv.org/rss/cs.AI',
            'raw_sha256': hashlib.sha256(raw).hexdigest(), 'raw_path': '/SYNTHETIC/not-persisted',
            'fetched_at': '2026-11-03T00:00:00+00:00', 'headers': {}}


class ArxivMonitorTests(unittest.TestCase):
    def test_science_categories_support_official_hyphenated_suffixes(self):
        for category in ('cond-mat.mtrl-sci','cond-mat.soft','physics.chem-ph','physics.bio-ph','physics.comp-ph','physics.data-an','cs.AI','q-bio.BM'):
            self.assertIn('cat:'+category,monitor.build_query({'categories':[category]}))
        with self.assertRaises(AcquisitionError):
            monitor.build_query({'categories':['cs.AI OR all:foo']})

    def test_census_sort_is_frozen_and_cannot_reuse_an_update_sort_cursor(self):
        raw=atom([atom_entry()],total=2)
        scope={'provider':'arxiv_api','categories':['cs.AI'],'sort_by':'submittedDate','sort_order':'ascending'}
        with patch.object(monitor.acquisition,'fetch',return_value=response(raw)) as fetch:
            found=monitor.discover(scope,limit=1)
        params=parse_qs(urlsplit(fetch.call_args.args[0]).query)
        self.assertEqual(['submittedDate'],params['sortBy'])
        self.assertEqual(['ascending'],params['sortOrder'])
        self.assertEqual('submittedDate',found['coverage']['sort_by'])
        self.assertEqual('ascending',found['coverage']['sort_order'])
        with self.assertRaises(AcquisitionError):
            monitor.discover({**scope,'sort_order':'descending'},found['cursor'],limit=1)

    def test_feed_keeps_every_candidate_before_any_rank_or_robotics_filter(self):
        raw = rss([rss_item('2611.00001v1', 'SYNTHETIC Important LLM'),
                   rss_item('2611.00002v1', 'SYNTHETIC Less popular robot baseline')])
        parsed = monitor.parse_feed(raw, source_url='https://rss.arxiv.org/rss/cs.AI', is_rss=True)
        self.assertEqual(2, len(parsed['candidates']))
        self.assertTrue(all(c['metadata']['content_status'] == 'metadata_only' for c in parsed['candidates']))
        self.assertNotIn('sections', parsed['candidates'][0])

    def test_replacement_versions_are_distinct_and_announcement_is_not_submission(self):
        raw = rss([rss_item('2611.00001v1'), rss_item('2611.00001v2', announce='replace-cross')])
        parsed = monitor.parse_feed(raw, source_url='https://rss.arxiv.org/rss/cs.AI', is_rss=True)
        self.assertEqual(['v1', 'v2'], [c['metadata']['arxiv_version'] for c in parsed['candidates']])
        second = parsed['candidates'][1]['metadata']
        self.assertEqual('replace-cross', second['announcement_type'])
        self.assertIsNone(second['first_submitted_at'])
        self.assertIsNone(second['version_at'])
        self.assertIn('2026-11-02', second['announced_at'])

    def test_missing_version_is_not_invented_as_v1(self):
        parsed = monitor.parse_feed(rss([rss_item('2611.00001')]), source_url='https://rss.arxiv.org/rss/cs.AI', is_rss=True)
        metadata = parsed['candidates'][0]['metadata']
        self.assertIsNone(metadata['version'])
        self.assertEqual('not_provided_by_feed', metadata['version_status'])

    def test_snapshot_resume_reads_same_feed_without_network_or_new_feed_shift(self):
        raw = rss([rss_item(f'2611.0000{i}v1') for i in range(1, 4)])
        with tempfile.TemporaryDirectory(prefix='rt-arxiv-synthetic-') as folder, patch.dict(os.environ, {'RT_DATA_DIR': folder}):
            with patch.object(monitor.acquisition, 'fetch', return_value=response(raw)) as fetch:
                first = monitor.discover({'provider': 'arxiv_rss', 'categories': ['cs.AI']}, limit=2)
                self.assertEqual(1, fetch.call_count)
            with patch.object(monitor.acquisition, 'fetch', side_effect=AssertionError('snapshot continuation must not refetch')):
                second = monitor.discover({'provider': 'arxiv_rss', 'categories': ['cs.AI']}, first['cursor'], limit=2)
        self.assertFalse(first['exhausted'])
        self.assertTrue(second['exhausted'])
        self.assertEqual('2611.00003v1', second['candidates'][0]['metadata']['arxiv_id'])
        self.assertEqual(first['cursor']['snapshot_sha256'], second['cursor']['snapshot_sha256'])

    def test_missing_rss_resume_snapshot_fails_without_silently_skipping(self):
        with tempfile.TemporaryDirectory(prefix='rt-arxiv-synthetic-') as folder, patch.dict(os.environ, {'RT_DATA_DIR': folder}):
            with self.assertRaises(AcquisitionError) as caught:
                monitor.discover({'provider': 'arxiv_rss', 'categories': ['cs.AI']}, {'snapshot_sha256': 'a' * 64, 'offset': 20})
        self.assertEqual('snapshot_missing', caught.exception.code)

    def test_rss_cursor_cannot_escape_raw_asset_directory(self):
        with self.assertRaises(AcquisitionError) as caught:
            monitor.discover({'provider': 'arxiv_rss', 'categories': ['cs.AI']}, {'snapshot_sha256': '../private'})
        self.assertEqual('invalid_cursor', caught.exception.code)

    def test_documented_query_fields_and_update_sort_preserve_author_identity_caveat(self):
        raw = atom([atom_entry()], total=9)
        with patch.object(monitor.acquisition, 'fetch', return_value=response(raw)) as fetch:
            result = monitor.discover({'provider': 'arxiv_api', 'categories': ['cs.CL'], 'keywords': ['tool use'],
                'authors': ['Jane Doe'], 'start_date': '2026-10-01', 'end_date': '2026-11-03'}, {'start': 2}, limit=1)
        params = parse_qs(urlsplit(fetch.call_args.args[0]).query)
        self.assertEqual(['lastUpdatedDate'], params['sortBy'])
        self.assertIn('(submittedDate:[202610010000 TO 202611040000] ANDNOT submittedDate:[202611040000 TO 202611040000])', params['search_query'][0])
        self.assertIn('au:"Jane Doe"', params['search_query'][0])
        self.assertFalse(result['coverage']['author_identity_verified'])
        self.assertEqual(3, result['cursor']['start'])
        self.assertEqual(monitor.DATE_SCOPE_POLICY,result['coverage']['calendar_date_policy'])
        self.assertEqual('2026-10-01T00:00:00Z',result['coverage']['calendar_date_bounds']['start_inclusive_utc'])
        self.assertEqual('2026-11-04T00:00:00Z',result['coverage']['calendar_date_bounds']['end_exclusive_utc'])

    def test_calendar_month_year_and_leap_boundaries_exclude_only_next_midnight(self):
        cases=[('2024-11-30','202412010000'),('2024-02-28','202402290000'),
               ('2024-02-29','202403010000'),('2025-02-28','202503010000'),
               ('2026-12-31','202701010000'),('2000-02-29','200003010000')]
        for day,end in cases:
            with self.subTest(day=day):
                query=monitor.build_query({'categories':[],'start_date':day,'end_date':day})
                self.assertEqual('(submittedDate:['+day.replace('-','')+'0000 TO '+end+'] ANDNOT submittedDate:['+end+' TO '+end+'])',query)

    def test_calendar_invalid_and_inverted_original_days_fail_before_network(self):
        cases=[{'start_date':'2025-02-29','end_date':'2025-03-01'},
               {'start_date':'1900-02-29','end_date':'1900-03-01'},
               {'start_date':'2026-1-01','end_date':'2026-01-01'},
               {'start_date':'2026-01-01T00:00:00Z','end_date':'2026-01-02'},
               {'start_date':20260101,'end_date':'2026-01-02'},
               {'start_date':'2026-02-01','end_date':'2026-01-31'},
               {'start_date':'2026-01-01','end_date':'2025-12-31'},
               {'start_date':'9999-12-31','end_date':'9999-12-31'}]
        for scope in cases:
            with self.subTest(scope=scope),patch.object(monitor.acquisition,'fetch',side_effect=AssertionError('invalid range must not fetch')):
                with self.assertRaises(AcquisitionError) as caught:
                    monitor.discover({'provider':'arxiv_api',**scope})
                self.assertEqual('invalid_scope',caught.exception.code)

    def test_old_last_minute_date_cursor_is_rejected_without_mutating_it(self):
        scope={'provider':'arxiv_api','categories':['cs.AI'],'start_date':'2024-11-01','end_date':'2024-11-30'}
        old_scope={'query':'(cat:cs.AI) AND submittedDate:[202411010000 TO 202411302359]',
                   'ids':None,'updated_since':None}
        old_cursor={'start':2000,'scope_key':hashlib.sha256(json.dumps(old_scope,sort_keys=True).encode()).hexdigest()}
        frozen=dict(old_cursor)
        with patch.object(monitor.acquisition,'fetch',side_effect=AssertionError('old scope must fail before network')):
            with self.assertRaises(AcquisitionError) as caught:
                monitor.discover(scope,old_cursor)
        self.assertEqual('invalid_cursor',caught.exception.code)
        self.assertEqual(frozen,old_cursor)

    def test_half_open_cursor_retains_all_source_metadata_and_exact_source_total(self):
        scope={'provider':'arxiv_api','categories':['cs.AI'],'start_date':'2024-11-01','end_date':'2024-11-30',
               'sort_by':'submittedDate','sort_order':'ascending'}
        last_minute=atom_entry('2412.00619v2').replace('2026-10-01T12:00:00Z','2024-11-30T23:59:14Z')
        # Every source entry is retained, including a hypothetical upstream
        # boundary anomaly; the connector never rewrites the source denominator.
        midnight=atom_entry('2412.00620v1').replace('2026-10-01T12:00:00Z','2024-12-01T00:00:00Z')
        with patch.object(monitor.acquisition,'fetch',return_value=response(atom([last_minute,midnight],total=9))):
            first=monitor.discover(scope,limit=2)
            second=monitor.discover(scope,first['cursor'],limit=2)
        self.assertEqual(2,len(first['candidates']))
        self.assertEqual(9,first['coverage']['total_reported'])
        self.assertEqual(2,first['coverage']['raw_entry_count'])
        self.assertEqual(4,second['cursor']['start'])
        self.assertEqual(first['cursor']['scope_key'],second['cursor']['scope_key'])
        self.assertFalse(first['coverage']['model_filter_applied'])
        with patch.object(monitor,'DATE_SCOPE_POLICY','SYNTHETIC-future-policy'),patch.object(monitor.acquisition,'fetch',side_effect=AssertionError('policy mismatch must fail')):
            with self.assertRaises(AcquisitionError) as caught:
                monitor.discover(scope,first['cursor'],limit=2)
        self.assertEqual('invalid_cursor',caught.exception.code)

    def test_non_date_id_poll_keeps_its_existing_cursor_scope(self):
        ids=['2611.00001']
        frozen_scope={'query':None,'ids':ids,'updated_since':None}
        cursor={'start':0,'scope_key':hashlib.sha256(json.dumps(frozen_scope,sort_keys=True).encode()).hexdigest()}
        with patch.object(monitor.acquisition,'fetch',return_value=response(atom([atom_entry()],total=1))):
            result=monitor.discover({'provider':'arxiv_api','ids':ids},cursor)
        self.assertEqual(cursor['scope_key'],result['cursor']['scope_key'])
        self.assertIsNone(result['coverage']['calendar_date_policy'])
        self.assertIsNone(result['coverage']['calendar_date_bounds'])

    def test_pinned_live_official_probe_proves_last_minute_omission_and_half_open_query(self):
        path=Path(monitor.__file__).resolve().parents[1]/'data/acceptance/census-boundary-probe-20261103T145353360444Z-3fc44187.json'
        if not path.is_file():
            self.skipTest('Local immutable live acquisition evidence is not included in this checkout')
        raw=path.read_bytes()
        self.assertEqual('d050a6aa8c1886af8c4d025e5a42765ed73b314dce693c071da3441118b99a2f',hashlib.sha256(raw).hexdigest())
        proof=json.loads(raw);queries=proof['boundary_queries']
        old=next(row for row in queries if '202411302359' in row['scope']['query'])
        half=next(row for row in queries if 'ANDNOT' in row['scope']['query'])
        self.assertEqual(0,old['result']['coverage']['total_reported'])
        self.assertEqual(1,half['result']['coverage']['total_reported'])
        self.assertEqual('2024-11-30T23:59:14Z',half['result']['candidates'][0]['metadata']['first_submitted_at'])
        expected=monitor.build_query({'categories':[],'start_date':'2024-11-30','end_date':'2024-11-30'})
        self.assertEqual(half['scope']['query'],expected)

    def test_unverified_affiliation_cannot_be_created_from_institution_name_query(self):
        with self.assertRaises(AcquisitionError) as caught:
            monitor.build_query({'institution': 'Stanford HAI'})
        self.assertEqual('institution_source_required', caught.exception.code)

    def test_unsupported_updated_date_range_is_not_silently_treated_as_official_filter(self):
        with self.assertRaises(AcquisitionError) as caught:
            monitor.build_query({'query': 'attention', 'start_date': '2026-11-01', 'date_field': 'lastUpdatedDate'})
        self.assertEqual('unsupported_date_filter', caught.exception.code)

    def test_raw_page_offsets_advance_even_when_identity_missing_is_reported(self):
        broken_identity = '<entry><id>https://example.org/not-arxiv</id><title>SYNTHETIC unresolved</title></entry>'
        raw = atom([atom_entry(), broken_identity], total=4)
        with patch.object(monitor.acquisition, 'fetch', return_value=response(raw)):
            result = monitor.discover({'provider': 'arxiv_api', 'query': 'attention'}, limit=2)
        self.assertEqual(2, result['cursor']['start'])
        self.assertEqual(1, len(result['candidates']))
        self.assertEqual(1, len(result['coverage']['unparsed_entries']))
        self.assertFalse(result['exhausted'])

    def test_api_window_boundary_requires_partition_without_claiming_exhaustion(self):
        raw = atom([atom_entry()], total=50000)
        with patch.object(monitor.acquisition, 'fetch', return_value=response(raw)):
            result = monitor.discover({'provider': 'arxiv_api', 'query': 'attention'}, {'start': 29999}, limit=1)
        self.assertTrue(result['coverage']['needs_partition'])
        self.assertFalse(result['exhausted'])

    def test_api_empty_page_with_reported_remaining_results_is_failure(self):
        with patch.object(monitor.acquisition, 'fetch', return_value=response(atom([], total=10))):
            with self.assertRaises(AcquisitionError) as caught:
                monitor.discover({'provider': 'arxiv_api', 'query': 'attention'}, limit=2)
        self.assertEqual('empty_page_inconsistent', caught.exception.code)

    def test_updated_watermark_stops_locally_but_keeps_crossing_page_metadata(self):
        raw = atom([atom_entry()], total=5000)
        with patch.object(monitor.acquisition, 'fetch', return_value=response(raw)) as fetch:
            result = monitor.discover({'provider': 'arxiv_api', 'query': 'attention',
                'updated_since': '2026-11-03T00:00:00+00:00'}, limit=1)
        self.assertTrue(result['exhausted'])
        self.assertTrue(result['coverage']['watermark_reached'])
        self.assertFalse(result['coverage']['query_history_exhausted'])
        self.assertEqual(1, len(result['candidates']))
        self.assertNotIn('lastUpdatedDate:', parse_qs(urlsplit(fetch.call_args.args[0]).query)['search_query'][0])

    def test_id_polling_does_not_invent_category_filter(self):
        raw = atom([atom_entry()], total=1)
        with patch.object(monitor.acquisition, 'fetch', return_value=response(raw)) as fetch:
            monitor.discover({'provider': 'arxiv_api', 'ids': ['2611.00001']})
        params = parse_qs(urlsplit(fetch.call_args.args[0]).query)
        self.assertEqual(['2611.00001'], params['id_list'])
        self.assertNotIn('search_query', params)

    def test_watermark_change_cannot_reuse_cursor_from_different_update_window(self):
        raw = atom([atom_entry()], total=2)
        with patch.object(monitor.acquisition, 'fetch', return_value=response(raw)):
            first = monitor.discover({'provider': 'arxiv_api', 'query': 'attention',
                'updated_since': '2026-11-01T00:00:00+00:00'}, limit=1)
        with self.assertRaises(AcquisitionError) as caught:
            monitor.discover({'provider': 'arxiv_api', 'query': 'attention',
                'updated_since': '2026-11-02T00:00:00+00:00'}, first['cursor'], limit=1)
        self.assertEqual('invalid_cursor', caught.exception.code)

    def test_atom_metadata_preserves_explicit_affiliation_but_not_formal_publication_claim(self):
        parsed = monitor.parse_feed(atom([atom_entry()], total=1), source_url='https://export.arxiv.org/api/query', is_rss=False)
        meta = parsed['candidates'][0]['metadata']
        self.assertEqual('Doe, Jane', meta['authors'][0]['name'])
        self.assertEqual(['Explicit Test Institute'], meta['affiliations'])
        self.assertEqual('journal_reference_reported_unverified', meta['publication_status'])
        self.assertEqual('10.0000/synthetic', meta['doi'])

    def test_truncated_xml_and_xml_entities_are_not_empty_success(self):
        for raw in (rss([rss_item('2611.00001v1')])[:-10], b'<!DOCTYPE rss [<!ENTITY x SYSTEM "file:///private">]><rss/>'):
            with self.assertRaises(AcquisitionError):
                monitor.parse_feed(raw, source_url='https://rss.arxiv.org/rss/cs.AI', is_rss=True)


if __name__ == '__main__':
    unittest.main()
