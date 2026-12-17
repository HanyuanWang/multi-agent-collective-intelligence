import unittest
from corpus_account_search import parse_output,output_items
class SearchAuditTests(unittest.TestCase):
 def test_model_written_links_are_not_tool_citations(self):
  with self.assertRaisesRegex(ValueError,'NOT_ACTUALLY_CALLED'):parse_output([{'type':'message','content':[{'text':'https://invented.example'}]}])
 def test_actual_query_and_citations_preserved(self):
  out=parse_output([{'type':'web_search_call','action':{'type':'search','queries':['真实联网查询']}},{'type':'message','content':[{'text':'原始公告显示融资。','annotations':[{'type':'url_citation','url':'https://issuer.example/notice','title':'公告','start_index':0}]}]}])
  self.assertEqual(out['actual_tool_calls'][0]['action']['queries'],['真实联网查询'])
  self.assertEqual(out['citations'][0]['url'],'https://issuer.example/notice')
 def test_tool_call_without_citations_is_not_success(self):
  with self.assertRaisesRegex(ValueError,'NO_URL_CITATIONS'):parse_output([{'type':'web_search_call','action':{'type':'search','queries':['实际查询']}}])
 def test_native_citations_do_not_invent_missing_tool_trace(self):
  out=parse_output([{'type':'message','content':[{'text':'引文','annotations':[{'type':'url_citation','url':'https://issuer.example/notice'}]}]}])
  self.assertEqual(out['actual_tool_calls'],[])
  self.assertEqual(out['tool_trace_status'],'PROVIDER_URL_CITATIONS_ONLY_ACTION_TRACE_UNAVAILABLE')
 def test_streaming_tool_items_are_also_preserved(self):
  event={'type':'response.output_item.done','item':{'type':'web_search_call','action':{'queries':['实际查询']}}}
  out=parse_output([{'type':'message','content':[{'text':'原文','annotations':[{'type':'url_citation','url':'https://issuer.example/notice'}]}]}],[event])
  self.assertEqual(out['actual_tool_calls'][0]['action']['queries'],['实际查询'])
 def test_empty_final_output_keeps_actual_sse_messages(self):
  msg={'type':'message','content':[{'text':'原文','annotations':[{'type':'url_citation','url':'https://issuer.example/notice'}]}]}
  events=[{'type':'response.output_item.done','item':msg},{'type':'response.completed','response':{'output':[]}}]
  self.assertEqual(output_items(events),[msg])
 def test_started_and_completed_are_one_tool_call(self):
  started={'type':'response.output_item.added','item':{'id':'ws_test','type':'web_search_call','status':'in_progress'}}
  done={'type':'response.output_item.done','item':{'id':'ws_test','type':'web_search_call','status':'completed','action':{'type':'search','queries':['实际查询']}}}
  msg={'type':'message','content':[{'text':'原文','annotations':[{'type':'url_citation','url':'https://issuer.example/notice'}]}]}
  events=[started,done,{'type':'response.output_item.done','item':msg},{'type':'response.completed','response':{'output':[]}}]
  out=parse_output(output_items(events),events)
  self.assertEqual(len(out['actual_tool_calls']),1)
