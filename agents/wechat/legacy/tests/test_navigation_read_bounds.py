import unittest
from unittest.mock import patch, MagicMock
import server
import wi_db as db

class NavigationReadBounds(unittest.TestCase):
    def test_facts_pagination_is_filtered_then_stably_ordered(self):
        conn=MagicMock();conn.execute.return_value.fetchall.return_value=[]
        context=MagicMock();context.__enter__.return_value=conn
        with patch.object(db,'connection',return_value=context):
            server.fact_rows(track='industry',q='AI',category='market',limit=101,offset=100,with_attribution=False)
        sql,args=conn.execute.call_args.args
        self.assertIn('ORDER BY f.extracted_at DESC,f.id LIMIT %s OFFSET %s',sql)
        self.assertEqual(args[-2:],[101,100])
        self.assertIn('f.value::text ILIKE %s',sql)
        self.assertEqual(args[:3],['industry','industry','AI'])

    def test_endpoint_bounds_pagination(self):
        with patch.object(server,'fact_rows',return_value=[]) as read:
            server.facts(limit=10000,offset=-1)
        read.assert_called_once_with('','','',limit=3000,offset=0)

    def test_operations_summary_excludes_large_payloads(self):
        with patch.object(db,'rows',return_value=[]) as read:
            server.jobs(limit=100,summary=True)
        sql,args=read.call_args.args
        self.assertNotIn('SELECT *',sql)
        self.assertNotIn('payload,',sql)
        self.assertIn("payload->>'article_id'",sql)
        self.assertIn('AS display_title',sql)
        self.assertIn("NULLIF(payload->>'subject','')",sql)
        self.assertIn("'collection_status',result->'collection_status'",sql)
        self.assertEqual(args,(100,))

    def test_full_job_endpoint_remains_available(self):
        with patch.object(db,'rows',return_value=[]) as read: server.jobs()
        self.assertEqual(read.call_args.args,('SELECT * FROM jobs ORDER BY created_at DESC,id LIMIT %s',(1000,)))

    def test_optional_overview_stats_never_trigger_full_scan(self):
        with patch.object(db,'one',return_value={}),patch.object(db,'rows',return_value=[]),patch.object(server,'fact_rows',return_value=[]),patch('wi_article_quality.overview') as growth:
            self.assertIsNone(server.overview(include_acquisition=False)['acquisition'])
        growth.assert_not_called()

    def test_growth_summary_preserves_metrics_without_returning_all_evidence(self):
        raw={'ready':True,'metrics':{'discovered_articles':9},'levels':{'L1':0},'months':[{'month':'2025-01'}],'snapshot_cache':{'ttl_seconds':15},'evidence_details':[{'source_url':'https://example.org'}]}
        with patch('wi_article_quality.overview',return_value=raw):
            summary=server.article_growth(summary=True)
            full=server.article_growth()
        self.assertEqual(summary['metrics'],raw['metrics'])
        self.assertEqual(summary['months'],raw['months'])
        self.assertEqual(summary['snapshot_cache'],raw['snapshot_cache'])
        self.assertNotIn('evidence_details',summary)
        self.assertEqual(full,raw)

    def test_jobs_can_page_history_with_bounded_summary(self):
        with patch.object(db,'rows',return_value=[]) as read: server.jobs(limit=101,summary=True,offset=100)
        sql,args=read.call_args.args
        self.assertTrue(sql.endswith('ORDER BY created_at DESC,id LIMIT %s OFFSET %s'))
        self.assertEqual(args,(101,100))

    def test_logs_summary_retains_message_and_job_reference(self):
        with patch.object(db,'rows',return_value=[]) as read: server.logs(limit=100,summary=True)
        sql,args=read.call_args.args
        self.assertIn('id,created_at,level,message,job_id',sql)
        self.assertNotIn('details',sql)
        self.assertEqual(args,(100,))

    def test_overview_only_attributes_displayed_facts(self):
        with patch.object(db,'one',return_value={}),patch.object(db,'rows',return_value=[]),patch.object(server,'fact_rows',side_effect=[[{'id':'f'}],[{'id':'i'}]]) as facts,patch('wi_article_quality.overview',return_value={}):
            result=server.overview()
        self.assertEqual([c.kwargs for c in facts.call_args_list],[{'category':'funding','limit':12},{'track':'industry','limit':12}])
        self.assertEqual(result['funding'],[{'id':'f'}])
        self.assertEqual(result['industry'],[{'id':'i'}])

if __name__=='__main__':unittest.main()
