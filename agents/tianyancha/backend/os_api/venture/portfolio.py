"""企业库读模型：不按采集轮次筛选。

设计约定（2026-12-02 起）
- `venture_vc_weekly_runs` 只是「某一次采集跑了什么」的运行日志，**不再决定页面显示哪些企业**。
- 页面读的是 `companies` 全表 + 每家最近一次融资事件，按融资日期倒序。
- 任何一轮采到的企业都留在库里，只增不减；小窗口采集不会再让列表变短。
"""


def _names(value):
    """投资机构列可能是字符串数组或对象数组，统一成名字列表。"""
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


COMPANY_SQL = '''
WITH ev AS (
  SELECT e.financing_event_id, e.company_id, e.financing_date, e.announcement_date,
         e.financing_round, e.financing_amount, e.currency, e.investors, e.lead_investors,
         e.evidence_status, e.discovered_at,
         count(*) OVER (PARTITION BY e.company_id) AS round_count,
         row_number() OVER (PARTITION BY e.company_id
                            ORDER BY e.financing_date DESC NULLS LAST,
                                     e.discovered_at DESC NULLS LAST) AS rn
  FROM venture_financing_events e
)
SELECT c.id AS company_id, c.name, c.industry, c.technology_route, c.product, c.location,
       c.founded_on, c.website, c.registry_id,
       c.primary_sector, c.sector_name, c.parent_sector, c.sector_status,
       c.classification_basis, c.classification_version, c.ai_relevance_status, c.technology_tags,
       c.details->>'legal_representative' AS legal_representative,
       c.details->>'registered_address'  AS registered_address,
       c.details->>'registered_capital'  AS registered_capital,
       c.details->>'district'            AS district,
       c.details->>'business_status'     AS business_status,
       ev.financing_event_id, ev.financing_date, ev.announcement_date,
       ev.financing_round, ev.financing_amount, ev.currency,
       ev.investors, ev.lead_investors, ev.evidence_status, ev.discovered_at,
       COALESCE(ev.round_count, 0) AS round_count
FROM companies c
LEFT JOIN ev ON ev.company_id = c.id AND ev.rn = 1
ORDER BY ev.financing_date DESC NULLS LAST, c.name
'''


def _has_events_table(conn):
    return conn.execute("SELECT to_regclass('venture_financing_events') AS relation").fetchone()['relation'] is not None


def portfolio(conn):
    """全库企业清单 + 每家最近一次融资，按融资日期倒序。"""
    if conn.execute("SELECT to_regclass('companies') AS relation").fetchone()['relation'] is None:
        return {'storage_ready': False, 'companies': [], 'metrics': {}, 'runs': 0}

    rows = conn.execute(COMPANY_SQL).fetchall()
    company_ids = [r['company_id'] for r in rows]
    event_ids = [r['financing_event_id'] for r in rows if r['financing_event_id']]

    people_map = {}
    if company_ids:
        for p in conn.execute(
            '''SELECT cp.company_id, p.name, cp.role FROM company_people cp
               JOIN people p ON p.id = cp.person_id
               WHERE cp.company_id = ANY(%s) ORDER BY cp.role''', (company_ids,)
        ).fetchall():
            people_map.setdefault(p['company_id'], []).append({'name': p['name'], 'role': p['role']})

    source_map = {}
    if event_ids:
        for s in conn.execute(
            '''SELECT financing_event_id, source_provider, source_record_id, source_url
               FROM venture_event_sources WHERE financing_event_id = ANY(%s)
               ORDER BY discovered_at''', (event_ids,)
        ).fetchall():
            source_map.setdefault(s['financing_event_id'], []).append({
                'provider': s['source_provider'],
                'record_id': s['source_record_id'],
                'url': s['source_url'],
            })

    companies = []
    for r in rows:
        tags = r['technology_tags']
        companies.append({
            'company_id': r['company_id'],
            'name': r['name'],
            'credit_code': r['registry_id'],
            'legal_representative': r['legal_representative'],
            'registered_address': r['registered_address'],
            'registered_capital': r['registered_capital'],
            'district': r['district'],
            'business_status': r['business_status'],
            'primary_sector': r['primary_sector'],
            'sector_name': r['sector_name'],
            'parent_sector': r['parent_sector'],
            'sector_status': r['sector_status'] or 'PRIMARY_SECTOR_PENDING',
            'classification_basis': r['classification_basis'],
            'classification_version': r['classification_version'],
            'ai_relevance_status': r['ai_relevance_status'],
            'industry': r['industry'],
            'technology_tags': ('、'.join(tags) if isinstance(tags, list) else r['technology_route']),
            'product': r['product'],
            'location': r['location'],
            'founded_on': r['founded_on'],
            'website': r['website'],
            'financing_event_id': r['financing_event_id'],
            'financing_date': str(r['financing_date']) if r['financing_date'] else None,
            'announcement_date': str(r['announcement_date']) if r['announcement_date'] else None,
            'financing_round': r['financing_round'],
            'financing_amount': r['financing_amount'],
            'currency': r['currency'],
            'investors': _names(r['investors']),
            'lead_investors': _names(r['lead_investors']),
            'evidence_status': r['evidence_status'],
            'discovered_at': r['discovered_at'].isoformat() if r['discovered_at'] else None,
            'round_count': int(r['round_count'] or 0),
            'people': people_map.get(r['company_id'], []),
            'sources': source_map.get(r['financing_event_id'], []),
        })

    metrics = {
        'companies': len(companies),
        'without_events': sum(1 for c in companies if not c['financing_event_id']),
        'classified': sum(1 for c in companies if c['sector_status'] == 'CLASSIFIED'),
        'events': 0, 'agencies': 0,
        'date_min': None, 'date_max': None,
        'last_collected_at': None,
    }
    if _has_events_table(conn):
        agg = conn.execute(
            '''SELECT count(*) AS events, min(financing_date) AS d_min, max(financing_date) AS d_max
               FROM venture_financing_events'''
        ).fetchone()
        metrics['events'] = int(agg['events'] or 0)
        metrics['date_min'] = str(agg['d_min']) if agg['d_min'] else None
        metrics['date_max'] = str(agg['d_max']) if agg['d_max'] else None

        agencies = set()
        for row in conn.execute('SELECT investors FROM venture_financing_events').fetchall():
            agencies.update(_names(row['investors']))
        metrics['agencies'] = len(agencies)

        if conn.execute("SELECT to_regclass('venture_vc_weekly_runs') AS relation").fetchone()['relation'] is not None:
            last = conn.execute('SELECT max(executed_at) AS t FROM venture_vc_weekly_runs').fetchone()
            metrics['last_collected_at'] = last['t'].isoformat() if last and last['t'] else None

    run_count = 0
    if conn.execute("SELECT to_regclass('venture_vc_weekly_runs') AS relation").fetchone()['relation'] is not None:
        run_count = conn.execute('SELECT count(*) AS n FROM venture_vc_weekly_runs').fetchone()['n']

    return {
        'storage_ready': True,
        'companies': companies,
        'metrics': metrics,
        'runs': int(run_count or 0),
        'scope': '全库累计视图：包含历次采集入库的全部企业，按最近一次融资日期倒序，不按采集轮次筛选',
    }
