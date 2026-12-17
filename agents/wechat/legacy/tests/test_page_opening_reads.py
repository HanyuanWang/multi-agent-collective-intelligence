import unittest
from unittest.mock import patch, MagicMock
import server
import wi_db as db

class PageReadTests(unittest.TestCase):
    def test_company_page_reads_only_selected_names(self):
        conn=MagicMock();conn.execute.return_value.fetchall.return_value=[{'id':'c1','name':'A'},{'id':'c2','name':'B'}]
        ctx=MagicMock();ctx.__enter__.return_value=conn
        with patch.object(db,'connection',return_value=ctx),patch.object(server,'fact_rows',return_value=[{'entity_name':'B','id':'oldfact'}]) as facts:
            result=server.companies(q='needle',limit=101,offset=100)
        self.assertEqual(result[0]['facts'],[])
        self.assertEqual(result[1]['facts'][0]['id'],'oldfact')
        facts.assert_called_once_with(track='startup',entity_names=['A','B'],limit=None,with_attribution=False)
        sql,args=conn.execute.call_args.args
        self.assertIn('LIMIT %s OFFSET %s',sql)
        self.assertEqual(args,('%needle%','%needle%',101,100))

    def test_detail_does_not_truncate_to_global_recent_facts(self):
        with patch.object(db,'one',return_value={'id':'c1','name':'A'}),patch.object(server,'fact_rows',return_value=[{'id':'older'}]) as facts:
            result=server.company('c1')
        facts.assert_called_once_with(track='startup',entity_names=['A'],limit=None)
        self.assertEqual(result['facts'][0]['id'],'older')

    def test_fact_filter_is_in_sql_before_any_limit(self):
        conn=MagicMock();conn.execute.return_value.fetchall.return_value=[]
        ctx=MagicMock();ctx.__enter__.return_value=conn
        with patch.object(db,'connection',return_value=ctx):
            server.fact_rows(track='startup',entity_names=['A'],limit=8,with_attribution=False)
        sql,args=conn.execute.call_args.args
        self.assertLess(sql.index('f.entity_name=ANY(%s)'),sql.index('LIMIT %s'))
        self.assertEqual(args[-2:],[['A'],8])

    def test_empty_company_page_never_reads_all_facts(self):
        with patch.object(db,'connection') as connect:
            self.assertEqual(server.fact_rows(entity_names=[]),[])
        connect.assert_not_called()

    def test_http_read_budget_does_not_change_worker_context(self):
        with patch.object(db.psycopg,'connect') as connect:
            with db.connection():pass
            self.assertNotIn('statement_timeout',connect.call_args.kwargs['options'])
            token=db.HTTP_READ_BUDGET.set(True)
            try:
                with db.connection():pass
                self.assertIn('statement_timeout=15000',connect.call_args.kwargs['options'])
                self.assertIn('lock_timeout=3000',connect.call_args.kwargs['options'])
            finally:db.HTTP_READ_BUDGET.reset(token)
            with db.connection():pass
            self.assertNotIn('statement_timeout',connect.call_args.kwargs['options'])

    def test_current_database_skips_schema_ddl(self):
        conn=MagicMock()
        conn.execute.return_value.fetchone.return_value={'name':'wechat_intelligence.wi_schema_migrations'}
        conn.execute.return_value.fetchall.return_value=[{'version':p.name} for p in (db.ROOT/'migrations').glob('*.sql')]
        ctx=MagicMock();ctx.__enter__.return_value=conn
        with patch.object(db,'connection',return_value=ctx):db.migrate()
        statements=[str(call.args[0]) for call in conn.execute.call_args_list]
        self.assertFalse(any('CREATE ' in sql or 'ALTER ' in sql or 'pg_advisory' in sql for sql in statements))
        self.assertTrue(any('lock_timeout' in sql for sql in statements))

    def test_unknown_company_is_404(self):
        with patch.object(db,'one',return_value=None):
            with self.assertRaises(server.HTTPException) as caught:server.company('missing')
        self.assertEqual(caught.exception.status_code,404)

if __name__=='__main__':unittest.main()
