import pg_store as s
with s.db() as c:
 c.execute("INSERT INTO daily_schedules(kind,target) SELECT 'keyword',canonical_query FROM query_groups ON CONFLICT DO NOTHING")
 c.execute("INSERT INTO account_month_coverage(account_id,start_at,end_at) SELECT sa.id,m::date,LEAST((m+interval '1 month')::date,current_date+1) FROM source_accounts sa CROSS JOIN generate_series('2025-01-01'::date,date_trunc('month',now()),interval '1 month') m WHERE sa.profile_url IS NOT NULL AND sa.id ~ '^[a-f0-9]{24}$' ON CONFLICT DO NOTHING")
 print('Keyword daily plans and real-profile month ledger populated; status uncovered, not executed')
