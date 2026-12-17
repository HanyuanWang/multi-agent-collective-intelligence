import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path('D:/YanXu/investment-agent/research-technology')
sys.path[:0]=[str(ROOT),str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps')]
from fastapi import FastAPI
from fastapi.testclient import TestClient
staged=Path(__file__).parent/'integration/rt_agent/topic_search_api.py'
if staged.exists():
    spec=importlib.util.spec_from_file_location('rt_agent.topic_search_api',staged)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
else:
    from rt_agent import topic_search_api as module
app=FastAPI();app.include_router(module.router)
client=TestClient(app)

class TopicAPIContract(unittest.TestCase):
    def test_building_is_unavailable_not_empty_results(self):
        with patch.object(module.topic_search,'search',return_value={'state':'index_not_ready','items':[]}):
            self.assertEqual(client.get('/api/topic-search/search?q=RSI').status_code,503)

    def test_year_intersection_and_filter_forwarding(self):
        with patch.object(module.topic_search,'search',return_value={'items':[]}) as search:
            response=client.get('/api/topic-search/search',params={'q':'RSI','year':2025,'start_date':'2024-11-03','end_date':'2026-11-02','subtopic':'rsi.self_improvement','sort':'citations','min_citations':5})
            self.assertEqual(response.status_code,200)
            self.assertEqual(search.call_args.kwargs['start_date'],'2025-01-01')
            self.assertEqual(search.call_args.kwargs['end_date'],'2025-12-31')
            self.assertEqual(search.call_args.kwargs['min_citations'],5)

    def test_invalid_date_and_empty_intersection_do_not_search(self):
        with patch.object(module.topic_search,'search') as search:
            for params in ({'start_date':'2025-02-30'},{'year':2025,'start_date':'2026-01-01'},{'start_date':'2026-03-01','end_date':'2026-02-01'}):
                self.assertEqual(client.get('/api/topic-search/search',params=params).status_code,422)
            search.assert_not_called()

    def test_limits_and_sort_validated_before_search(self):
        with patch.object(module.topic_search,'search') as search:
            for params in ({'offset':100001},{'limit':101},{'min_citations':-1},{'sort':'random'},{'q':'x'*501}):
                self.assertEqual(client.get('/api/topic-search/search',params=params).status_code,422)
            search.assert_not_called()

    def test_public_projection_removes_host_paths_and_credentials(self):
        payload={'items':[{'title':'A paper','source_url':'https://arxiv.org/abs/2501.00001','code_url':'javascript:alert(1)','api_key':'test-secret','cache_path':'D:/private/file'}]}
        with patch.object(module.topic_search,'search',return_value=payload):
            item=client.get('/api/topic-search/search?q=RSI').json()['items'][0]
            self.assertEqual(item['title'],'A paper')
            self.assertEqual(item['source_url'],payload['items'][0]['source_url'])
            self.assertNotIn('api_key',item);self.assertNotIn('cache_path',item)
            self.assertIsNone(item['code_url'])

    def test_similar_id_validation(self):
        with patch.object(module.topic_search,'similar') as similar:
            self.assertEqual(client.get('/api/topic-search/papers/bad%20id/similar').status_code,422)
            similar.assert_not_called()

    def test_search_get_does_not_accept_mutation(self):
        self.assertEqual(client.post('/api/topic-search/search',json={'q':'RSI'}).status_code,405)

if __name__=='__main__':unittest.main(verbosity=2)
