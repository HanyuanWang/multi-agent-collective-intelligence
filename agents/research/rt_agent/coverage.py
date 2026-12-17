"""Coverage metrics keep denominators and observation windows explicit."""
from . import store


def snapshot():
    source = store.one('''SELECT
        count(*) FILTER(WHERE config->>'owner_agent'='research-technology') AS denominator,
        count(*) FILTER(WHERE config->>'owner_agent'='research-technology' AND
            (last_success_at>=now()-interval '24 hours' OR (last_failure->>'checked_at') IS NOT NULL)) AS observed,
        count(*) FILTER(WHERE config->>'owner_agent'='research-technology' AND last_success_at>=now()-interval '24 hours') AS readable
        FROM source_registry''')
    checked = store.one('''SELECT count(DISTINCT source_id) AS n FROM source_checks
                           WHERE checked_at>=now()-interval '24 hours' ''')['n']
    failed = store.rows('''SELECT r.id,r.config->>'name' AS name,r.last_failure FROM source_registry r
                           WHERE r.last_failure IS NOT NULL AND r.config->>'owner_agent'='research-technology' ''')
    return {'data_as_of': store.timestamp(), 'window': 'past_24_hours',
            'source_entry_checks': {'numerator': checked, 'denominator': source['denominator'], 'unit': 'distinct_owned_source'},
            'source_entry_readable': {'numerator': source['readable'], 'denominator': source['denominator'], 'unit': 'distinct_owned_source'},
            'exceptions': failed, 'human_audit': {'status': 'not_completed', 'sample_count': 0},
            'boundary': '入口检查与研究成果获取分别计数；不代表全文、深度分析或历史覆盖',
            'paper_content': store.rows("""SELECT v.document->>'content_status' AS status,count(*) AS numerator
                FROM research_artifacts a JOIN artifact_versions v ON a.current_version=v.id
                WHERE a.kind='paper' GROUP BY v.document->>'content_status'"""),
            'paper_denominator': store.one("SELECT count(*) AS n FROM research_artifacts WHERE kind='paper'")['n']}
