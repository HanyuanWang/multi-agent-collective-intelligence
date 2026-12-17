"""Bounded batch status for the existing workbench; counts persisted results only."""

def status(conn,job_id,after_event_id=0):
    job=conn.execute('SELECT * FROM weekly_scholar_jobs WHERE job_id=%s',(job_id,)).fetchone()
    if not job:return None
    people=conn.execute("""SELECT i.*,p.name FROM weekly_scholar_items i
      JOIN author_profiles p ON p.author_id=i.author_id WHERE i.job_id=%s ORDER BY i.ordinal""",(job_id,)).fetchall()
    calls=conn.execute("""SELECT count(*) FILTER(WHERE status!='reserved' AND usage_source IS DISTINCT FROM 'not_started') AS actual_calls,
      count(*) FILTER(WHERE status IN ('running','usage_unknown') OR
        (status IN ('succeeded','failed') AND (input_tokens IS NULL OR output_tokens IS NULL))) AS usage_missing,
      sum(input_tokens) AS reported_input_tokens,sum(output_tokens) AS reported_output_tokens,
      count(*) FILTER(WHERE status!='reserved' AND cost IS NULL AND usage_source IS DISTINCT FROM 'not_started') AS cost_missing
      FROM weekly_scholar_model_calls WHERE job_id=%s""",(job_id,)).fetchone()
    fees=conn.execute("""SELECT currency,sum(cost) AS reported_cost FROM weekly_scholar_model_calls
      WHERE job_id=%s AND cost IS NOT NULL GROUP BY currency""",(job_id,)).fetchall()
    events=conn.execute('SELECT * FROM weekly_scholar_events WHERE job_id=%s AND event_id>%s ORDER BY event_id LIMIT 100',(job_id,max(0,int(after_event_id)))).fetchall()
    complete=[p for p in people if p['status'] in {'completed','completed_with_gaps'}]
    scored=sum(len(p['score_status'])==6 and all(d.get('score_status')=='SCORED' for d in p['score_status'].values()) for p in people)
    new_companies=set();updated_companies=set()
    for p in people:
        receipt=(p['checkpoint'] or {}).get('company_saved') or {}
        new_companies.update(receipt.get('created_company_ids') or [])
        updated_companies.update(receipt.get('updated_company_ids') or [])
    return {'job':job,'people':people,'events':events,'usage':dict(calls), 'reported_fees':fees,
      'counts':{'selected':len(people),'target':job['target_count'],'pending':len(people)-len(complete),
        'completed':len(complete),'six_dimensions_scored':scored,
        'startup_investigated':sum(p['startup_search_completed_at'] is not None for p in people),
        'confirmed_founders':sum(p['startup_status']=='FOUNDER_CONFIRMED' for p in people),
        'pending_startup_relations':sum(p['startup_status'] in {'STARTUP_CANDIDATE','IDENTITY_UNCERTAIN'} for p in people),
        'created_companies':len(new_companies),'updated_existing_companies':len(updated_companies-new_companies)}}
