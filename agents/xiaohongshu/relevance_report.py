import pg_store as s
import json
with s.db() as c:
 summary={
 'notes':c.execute('SELECT count(*) AS n FROM raw_notes').fetchone()['n'],
 'categories':c.execute('SELECT category,count(*) AS n FROM note_analysis GROUP BY 1').fetchall(),
 'source_selection':c.execute('SELECT research_status,count(*) AS n FROM source_accounts GROUP BY 1').fetchall(),
 'unique_notes_with_date_proofs':c.execute("SELECT count(DISTINCT note_id) AS n FROM publication_evidence WHERE precision IN ('timestamp','day')").fetchone()['n'],
 'high_value':c.execute("SELECT count(*) AS n FROM note_analysis a LEFT JOIN note_scope sc USING(note_id) WHERE a.category IN ('ai_venture_event','ai_investment_view') AND a.value_score>=65 AND coalesce(sc.status,'date_unknown')<>'outside_scope'").fetchone()['n'],
 'publication_proofs':c.execute('SELECT precision,count(*) AS n FROM publication_evidence GROUP BY 1').fetchall(),
 'model_calls':c.execute('SELECT status,count(*) AS n FROM model_calls GROUP BY 1').fetchall(),
 'claims':c.execute('SELECT kind,count(*) AS n FROM structured_claims GROUP BY 1').fetchall(),
 'browser':c.execute('SELECT status,reason FROM browser_state WHERE id=1').fetchone()}
 (s.ROOT/'runtime'/'relevance-run-report.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
 print(json.dumps(summary,ensure_ascii=False))
