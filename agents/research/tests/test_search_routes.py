"""Search HTTP contract tests: no database writes or upstream requests."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(ROOT)]
from fastapi import FastAPI
import httpx
from psycopg.errors import QueryCanceled
from rt_agent import monitor_api


class SearchRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        app = FastAPI()
        app.include_router(monitor_api.router)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver')

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_all_filters_reach_search_on_existing_routes(self):
        for route, kind in (('/api/candidates', None), ('/api/papers', 'paper'), ('/api/research-results', 'research')):
            with self.subTest(route=route), patch('rt_agent.research_search.search', return_value={'items': [], 'total': 0}) as search:
                response = await self.client.get(route, params={'q': 'Ada Lovelace', 'field': 'author', 'sort': 'newest',
                    'stage': 'fulltext', 'category': 'cs.AI', 'start_date': '2024-11-03',
                    'end_date': '2026-11-02', 'include_unknown_dates': 'true', 'offset': 50, 'limit': 25})
                self.assertEqual(200, response.status_code)
                search.assert_called_once_with('Ada Lovelace', kind, 50, 25, '2024-11-03', '2026-11-02',
                    include_unknown_dates=True, field='author', sort='newest', category='cs.AI', stage='fulltext')

    async def test_all_and_specific_kinds(self):
        for kind, expected in (('all', None), ('repository', 'repository'), ('paper', 'paper')):
            with self.subTest(kind=kind), patch('rt_agent.research_search.search', return_value={'items': [], 'total': 0}) as search:
                response = await self.client.get('/api/research-results', params={'kind': kind})
                self.assertEqual(200, response.status_code)
                self.assertEqual(expected, search.call_args.args[1])

    async def test_invalid_query_options_rejected_before_search(self):
        with patch('rt_agent.research_search.search') as search:
            for params in ({'field': 'bad'}, {'sort': 'rank; DROP'}, {'stage': 'complete'}, {'q': 'x' * 501}):
                with self.subTest(params=str(params)[:70]):
                    response = await self.client.get('/api/research-results', params=params)
                    self.assertEqual(422, response.status_code)
            search.assert_not_called()

    async def test_backend_validation_is_422_not_internal_error(self):
        with patch('rt_agent.research_search.search', side_effect=ValueError('Date range is reversed')):
            response = await self.client.get('/api/research-results')
        self.assertEqual(422, response.status_code)

    async def test_database_timeout_has_actionable_retry_response(self):
        with patch('rt_agent.research_search.search', side_effect=QueryCanceled('internal details')):
            response = await self.client.get('/api/research-results')
        self.assertEqual(503, response.status_code)
        self.assertEqual('3', response.headers['retry-after'])
        self.assertNotIn('internal details', response.text)


if __name__ == '__main__':
    unittest.main()
