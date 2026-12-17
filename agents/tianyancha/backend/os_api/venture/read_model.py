"""Shared database read model for the existing workbench."""
from .rules import screen

def company_rows(conn):
    rows = conn.execute('''SELECT c.id,c.name,c.founded_on,c.location,c.industry,
      c.technology_route,COALESCE(NULLIF(c.product,''),products.description) AS product,e.financing_date,e.financing_round,e.financing_amount,
      e.currency,e.investors,e.updated_at
      FROM companies c LEFT JOIN LATERAL (
        SELECT * FROM venture_financing_events WHERE company_id=c.id
        ORDER BY financing_date DESC NULLS LAST,announcement_date DESC NULLS LAST,discovered_at DESC LIMIT 1
      ) e ON true LEFT JOIN LATERAL (
        SELECT string_agg(DISTINCT name,'、') AS description FROM investment_products
        WHERE company_id=c.id AND superseded_by IS NULL
      ) products ON true ORDER BY e.financing_date DESC NULLS LAST,c.name''').fetchall()
    result=[]
    for row in rows:
        topics=screen(row)['topics']
        if topics:
            result.append(dict(row,topics=topics,investors=row['investors'] or []))
    return result

def company_timeline(conn, company_id):
    events = conn.execute('SELECT * FROM venture_financing_events WHERE company_id=%s ORDER BY financing_date DESC NULLS LAST,announcement_date DESC NULLS LAST,discovered_at DESC',(company_id,)).fetchall()
    for event in events:
        event['sources'] = conn.execute('SELECT * FROM venture_event_sources WHERE financing_event_id=%s ORDER BY discovered_at',(event['financing_event_id'],)).fetchall()
        event['versions'] = conn.execute('SELECT * FROM venture_event_versions WHERE financing_event_id=%s ORDER BY id DESC',(event['financing_event_id'],)).fetchall()
    return events

def run_summary(conn,run_id):
    run=conn.execute('SELECT * FROM venture_runs WHERE id=%s',(run_id,)).fetchone()
    if not run:
        return None
    changes=run['stats'].get('event_changes',[])
    company_ids=list(dict.fromkeys(change['company_id'] for change in changes))
    companies=conn.execute('SELECT id,name FROM companies WHERE id=ANY(%s) ORDER BY name',(company_ids,)).fetchall() if company_ids else []
    items=conn.execute('SELECT company_id,status,next_page,attempts,error_code FROM venture_run_items WHERE run_id=%s ORDER BY company_id',(run_id,)).fetchall()
    calls=conn.execute('SELECT status,count(*) AS count FROM venture_call_ledger WHERE run_id=%s GROUP BY status',(run_id,)).fetchall()
    return {'id':run_id,'status':run['status'],'filters':run['filters'],
            'capabilities':run['capabilities'],'created_at':run['created_at'],
            'updated_at':run['updated_at'],'reserved_calls':run['reserved_calls'],
            'max_calls':run['max_calls'],'call_states':calls,'items':items,
            'changed_companies':companies,'event_changes':changes,
            'new_events':len({c['event_id'] for c in changes if c['action']=='created'}),
            'updated_events':len({c['event_id'] for c in changes if c['action']=='updated'}),
            'merged_events':len({c['event_id'] for c in changes if c['action']=='merged'})}
