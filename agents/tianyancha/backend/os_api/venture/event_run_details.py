"""Local event run status; does not query providers or legacy monitor runs."""
def run_details(conn, run_id):
    if conn.execute("SELECT to_regclass('venture_event_discovery_runs') AS r").fetchone()['r'] is None:
        return None
    run=conn.execute('SELECT * FROM venture_event_discovery_runs WHERE id=%s',(run_id,)).fetchone()
    if not run:return None
    counts={row['status']:row['n'] for row in conn.execute('SELECT status,count(*) AS n FROM venture_event_processing WHERE run_id=%s GROUP BY status',(run_id,)).fetchall()}
    pages=conn.execute('SELECT count(*) AS n FROM venture_event_discovery_pages WHERE run_id=%s',(run_id,)).fetchone()['n']
    # 'complete' is only the raw pagination checkpoint, never the whole workflow.
    return {'id':run['id'],'mode':'financing_event_discovery','status':run['status'],
        'all_pages_collected':run['complete'],'query':run['query'],'saved_pages':pages,
        'reserved_calls':run['reserved_calls'],'max_calls':run['max_calls'],
        'processing_counts':counts,'error_code':run['error_code'],
        'created_at':run['created_at'],'updated_at':run['updated_at'],
        'billing_verified':False,'actual_cost':None,
        'note':'分页结束不代表企业资料核验与入库完成；预留调用数不是实际扣费账单。'}
