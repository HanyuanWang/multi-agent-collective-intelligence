"""Read model for weekly VC scouting runs (investor agency -> portfolio -> start-up).

The workbench renders exactly what a run recorded: which agencies were queried,
which were unmatched, and which financing events that run admitted. Nothing is
recomputed from a date window, so a later run cannot silently rewrite history.
"""

EMPTY = {
    'storage_ready': False,
    'run': None,
    'coverage': [],
    'failures': [],
    'limitations': [],
    'companies': [],
    'runs': [],
}


def _names(value):
    """Normalise an investor column that may hold strings or objects."""
    result = []
    for item in value or []:
        if isinstance(item, str):
            if item:
                result.append(item)
        elif isinstance(item, dict):
            for key in ('name', 'investor_name', 'company_name'):
                if item.get(key):
                    result.append(str(item[key]))
                    break
    return result


def weekly_runs(conn, limit=15):
    """可选轮次清单，供页面切换查看历史采集结果。"""
    if conn.execute("SELECT to_regclass('venture_vc_weekly_runs') AS relation").fetchone()['relation'] is None:
        return []
    rows = conn.execute(
        '''SELECT id,window_start,window_end,executed_at,agencies_total,agencies_matched,
                  records_in_window,ai_companies,trigger_kind,
                  jsonb_array_length(COALESCE(event_ids,'[]'::jsonb)) AS events
           FROM venture_vc_weekly_runs
           ORDER BY executed_at DESC LIMIT %s''', (limit,)
    ).fetchall()
    return [{
        'id': r['id'],
        'window_start': str(r['window_start']),
        'window_end': str(r['window_end']),
        'executed_at': r['executed_at'].isoformat() if r['executed_at'] else None,
        'agencies_total': r['agencies_total'],
        'agencies_matched': r['agencies_matched'],
        'records_in_window': r['records_in_window'],
        'ai_companies': r['ai_companies'],
        'events': r['events'],
        'trigger_kind': r['trigger_kind'],
    } for r in rows]


def latest_weekly(conn, run_id=None):
    if conn.execute("SELECT to_regclass('venture_vc_weekly_runs') AS relation").fetchone()['relation'] is None:
        return dict(EMPTY)

    if run_id:
        run = conn.execute('SELECT * FROM venture_vc_weekly_runs WHERE id=%s', (run_id,)).fetchone()
        if run is None:
            raise LookupError(run_id)
    else:
        # 优先展示"有实际产出"的最近一轮：配额中断产生的空跑记录（agencies_matched=0）
        # 不覆盖上一轮真实结果，否则页面会出现 0/30 的假象。全部空跑时才回落到最新一条。
        run = conn.execute(
            '''SELECT * FROM venture_vc_weekly_runs
               ORDER BY (COALESCE(agencies_matched,0) > 0) DESC, executed_at DESC, id DESC LIMIT 1'''
        ).fetchone()
    if not run:
        state = dict(EMPTY)
        state['storage_ready'] = True
        return state

    event_ids = run['event_ids'] or []
    companies = []
    if event_ids:
        rows = conn.execute(
            '''SELECT e.financing_event_id,e.company_id,e.financing_date,e.announcement_date,
                      e.financing_round,e.financing_amount,e.currency,e.investors,
                      e.lead_investors,e.evidence_status,e.discovered_at,
                      c.name,c.industry,c.technology_route,c.product,c.location,
                      c.founded_on,c.website,c.registry_id,
                      c.primary_sector,c.sector_name,c.parent_sector,c.sector_status,
                      c.classification_basis,c.classification_version,c.ai_relevance_status,
                      c.technology_tags,
                      c.details->>'legal_representative' AS legal_representative,
                      c.details->>'registered_address' AS registered_address,
                      c.details->>'registered_capital' AS registered_capital,
                      c.details->>'district' AS district,
                      c.details->>'business_status' AS business_status
               FROM venture_financing_events e
               JOIN companies c ON c.id=e.company_id
               WHERE e.financing_event_id = ANY(%s)
               ORDER BY e.financing_date DESC NULLS LAST,c.name''',
            (event_ids,),
        ).fetchall()
        for row in rows:
            people = conn.execute(
                '''SELECT p.name,cp.role FROM company_people cp
                   JOIN people p ON p.id=cp.person_id
                   WHERE cp.company_id=%s ORDER BY cp.role''',
                (row['company_id'],),
            ).fetchall()
            sources = conn.execute(
                '''SELECT source_provider,source_record_id,source_url
                   FROM venture_event_sources WHERE financing_event_id=%s
                   ORDER BY discovered_at''',
                (row['financing_event_id'],),
            ).fetchall()
            companies.append({
                'company_id': row['company_id'],
                'name': row['name'],
                'credit_code': row['registry_id'],
                'legal_representative': row['legal_representative'],
                'registered_address': row['registered_address'],
                'registered_capital': row['registered_capital'],
                'district': row['district'],
                'business_status': row['business_status'],
                'primary_sector': row['primary_sector'],
                'sector_name': row['sector_name'],
                'parent_sector': row['parent_sector'],
                'sector_status': row['sector_status'] or 'PRIMARY_SECTOR_PENDING',
                'classification_basis': row['classification_basis'],
                'classification_version': row['classification_version'],
                'ai_relevance_status': row['ai_relevance_status'],
                'industry': row['industry'],
                'technology_tags': ('、'.join(row['technology_tags']) if isinstance(row['technology_tags'], list)
                                    else row['technology_route']),
                'product': row['product'],
                'location': row['location'],
                'founded_on': row['founded_on'],
                'website': row['website'],
                'financing_event_id': row['financing_event_id'],
                'financing_date': str(row['financing_date']) if row['financing_date'] else None,
                'announcement_date': str(row['announcement_date']) if row['announcement_date'] else None,
                'financing_round': row['financing_round'],
                'financing_amount': row['financing_amount'],
                'currency': row['currency'],
                'investors': _names(row['investors']),
                'lead_investors': _names(row['lead_investors']),
                'evidence_status': row['evidence_status'],
                'discovered_at': row['discovered_at'].isoformat() if row['discovered_at'] else None,
                'people': [{'name': p['name'], 'role': p['role']} for p in people],
                'sources': [{'provider': s['source_provider'],
                             'record_id': s['source_record_id'],
                             'url': s['source_url']} for s in sources],
            })

    return {
        'storage_ready': True,
        'run': {
            'id': run['id'],
            'window_start': str(run['window_start']),
            'window_end': str(run['window_end']),
            'executed_at': run['executed_at'].isoformat() if run['executed_at'] else None,
            'agencies_total': run['agencies_total'],
            'agencies_matched': run['agencies_matched'],
            'records_fetched': run['records_fetched'],
            'records_in_window': run['records_in_window'],
            'ai_events': run['ai_events'],
            'ai_companies': run['ai_companies'],
            'api_calls': run['api_calls'],
            'cost_note': run['cost_note'],
            'window_days': run.get('window_days'),
            'trigger_kind': run.get('trigger_kind'),
            'job_id': run.get('job_id'),
        },
        'coverage': run['agency_coverage'] or [],
        'failures': run['failures'] or [],
        'limitations': run['limitations'] or [],
        'companies': companies,
        'runs': weekly_runs(conn),
        'metric_scope': 'Latest saved weekly VC run; counts describe that run only',
    }
