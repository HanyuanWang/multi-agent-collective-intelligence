"""Gate official 20-person mode on persisted five-person acceptance evidence."""

def acceptance_check(conn,job_id):
    job=conn.execute('SELECT * FROM weekly_scholar_jobs WHERE job_id=%s',(job_id,)).fetchone()
    failures=[]
    if not job:return {'passed':False,'failures':['job_missing']}
    if job['target_count']!=5:failures.append('not_five_person_acceptance_batch')
    if job['status'] not in {'completed','completed_with_gaps'}:failures.append('job_not_complete')
    config=job['config']
    if not config.get('acceptance_eligible'):failures.append('selection_not_acceptance_eligible')
    if not config.get('formal_date_order_verified'):failures.append('formal_date_order_not_verified')
    if not config.get('browser_validation_receipt'):failures.append('real_web_validation_missing')
    people=conn.execute('SELECT * FROM weekly_scholar_items WHERE job_id=%s ORDER BY ordinal',(job_id,)).fetchall()
    if len(people)!=5 or len({p['author_id'] for p in people})!=5:failures.append('five_unique_scholars_missing')
    for p in people:
        aid=str(p['author_id']);cp=p['checkpoint']
        if p['status'] not in {'completed','completed_with_gaps'}:failures.append(aid+':unfinished')
        if not p['startup_search_completed_at']:failures.append(aid+':startup_not_investigated')
        if not cp.get('profile_saved'):failures.append(aid+':profile_not_saved')
        if len(p['score_status'])!=6:failures.append(aid+':six_dimension_status_missing')
        if not cp.get('startup',{}).get('search_receipts'):failures.append(aid+':search_receipts_missing')
        if p['startup_status']=='FOUNDER_CONFIRMED' and not cp.get('company_saved',{}).get('relationship_evidence_ids'):
            failures.append(aid+':founder_company_relation_missing')
    calls=conn.execute('SELECT status,input_tokens,output_tokens FROM weekly_scholar_model_calls WHERE job_id=%s',(job_id,)).fetchall()
    if not any(c['status']=='succeeded' for c in calls):failures.append('successful_real_model_call_missing')
    if any(c['status'] in {'running','reserved','usage_unknown'} for c in calls):failures.append('model_usage_unresolved')
    if job['tokens_used']>job['token_budget']:failures.append('token_budget_exceeded')
    return {'passed':not failures,'failures':failures,'job_id':str(job_id),
      'scope':'database_gate_only; browser receipt and source accuracy require actual review'}
