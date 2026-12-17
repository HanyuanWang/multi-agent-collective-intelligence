"""Read only actual event-first runs, never legacy company monitoring counts."""
from .financing_event_discovery import readiness

def latest_discovery(conn):
    empty={'metrics':readiness()['metrics'],'companies':[], 'run':None,
           'processing_counts':{},'storage_ready':False}
    tables=('venture_event_discovery_runs','venture_event_discovery_pages',
            'venture_event_discovery_admissions','venture_event_processing')
    if any(conn.execute('SELECT to_regclass(%s) AS relation',(table,)).fetchone()['relation'] is None for table in tables):
        return empty
    empty['storage_ready']=True
    run=conn.execute('SELECT * FROM venture_event_discovery_runs ORDER BY created_at DESC,id DESC LIMIT 1').fetchone()
    if not run:return empty
    run_id=run['id']
    metrics=dict(empty['metrics'])
    metrics['api_calls']=run['reserved_calls']
    # Count distinct provider event identities, not repeated pagination records.
    metrics['queried_events']=conn.execute('''SELECT count(*) AS n FROM (
        SELECT DISTINCT e->>'source_provider',e->>'source_record_id'
        FROM venture_event_discovery_pages p,LATERAL jsonb_array_elements(p.records) e
        WHERE p.run_id=%s) x''',(run_id,)).fetchone()['n']
    rows=conn.execute('''SELECT a.*,c.name FROM venture_event_discovery_admissions a
        JOIN companies c ON c.id=a.company_id WHERE a.run_id=%s
        ORDER BY a.created_at DESC,a.source_record_id''',(run_id,)).fetchall()
    companies={}
    round_sets={key:set() for key in ('seed_companies','angel_companies','pre_a_companies','a_companies')}
    keys={'种子轮':'seed_companies','天使轮':'angel_companies','Pre-A轮':'pre_a_companies','A轮':'a_companies','A+轮':'a_companies'}
    newly_inserted=set()
    for row in rows:
        event=row['event_snapshot'];profile=row['profile_snapshot'];fields=profile.get('fields',{})
        cid=row['company_id']
        if profile.get('new_company_created') is True:newly_inserted.add(cid)
        round_key=keys.get(event.get('financing_round'))
        if round_key:round_sets[round_key].add(cid)
        current=companies.get(cid)
        rank=(event.get('financing_date') or '',event.get('announcement_date') or '',row['source_record_id'])
        if current and current['_rank']>=rank:continue
        companies[cid]={'id':cid,'name':row['name'],'primary_sector':profile.get('primary_sector'),
            'founded_on':fields.get('founded_on'),'location':fields.get('office_city') or fields.get('city') or fields.get('province'),
            'financing_date':event.get('financing_date'),'announcement_date':event.get('announcement_date'),
            'financing_round':event.get('financing_round'),'financing_amount':event.get('financing_amount'),
            'currency':event.get('currency'),'investors':sum((event.get(k) or [] for k in ('lead_investors','follow_investors','other_investors')),[]),
            'founders':fields.get('founders') or [],'competitive_evidence':fields.get('competitive_advantage'),
            'source_url':event.get('source_url'),'_rank':rank}
    metrics.update({key:len(value) for key,value in round_sets.items()})
    metrics['new_companies']=metrics['inserted_companies']=len(newly_inserted)
    metrics['ai_companies']=metrics['enriched_companies']=len(companies)
    counts={r['status']:r['n'] for r in conn.execute('SELECT status,count(*) AS n FROM venture_event_processing WHERE run_id=%s GROUP BY status',(run_id,)).fetchall()}
    metrics['failures']=counts.get('FAILED',0)
    metrics['restricted']=int(run.get('error_code') in ('SOURCE_NOT_ENTITLED','EVENT_FEED_UNAVAILABLE'))
    for company in companies.values():company.pop('_rank')
    return {'metrics':metrics,'companies':list(companies.values()),'storage_ready':True,
            'processing_counts':counts,'run':{'id':run_id,'status':run['status'],'query':run['query'],
                'error_code':run['error_code'],'created_at':run['created_at'],
                'all_pages_collected':run['complete']},
            'metric_scope':'Latest saved event-discovery run; AI/enriched counts include admitted companies only; reserved calls are not a billing receipt'}
