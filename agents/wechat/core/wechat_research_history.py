"""Read the retained research evidence chain without promoting its conclusions."""
import wi_db as db


def history(article, limit=20, offset=0):
    if not 1 <= limit <= 100 or offset < 0:
        raise ValueError('Invalid evidence pagination')
    aid = article['id']
    eligible = '''FROM cq_active_claims c
      JOIN cq_active_documents d ON d.id=c.document_id
      JOIN cq_active_observations o ON o.id=c.observation_id
      WHERE c.article_id=%s'''
    total = db.one('SELECT count(*) n '+eligible, (aid,))['n']
    claims = db.rows('SELECT c.*,d.source_hash '+eligible+
                    ' ORDER BY c.research_id LIMIT %s OFFSET %s', (aid,limit,offset))
    ids = [c['research_id'] for c in claims]
    for c in claims:
        c['matches_current_article_version'] = c['article_version'] == article['version']
    quantities = db.rows('SELECT * FROM cq_active_quantities WHERE research_id=ANY(%s) ORDER BY research_id',(ids,)) if ids else []
    case_total = db.one('SELECT count(*) n FROM cq_active_cases WHERE research_id=ANY(%s)',(ids,))['n'] if ids else 0
    cases = db.rows('''SELECT id,research_id,cohort,outcome,conclusion,comparison,verified_at,evidence_count,created_at
      FROM cq_active_cases WHERE research_id=ANY(%s) ORDER BY created_at DESC,id LIMIT 100''',(ids,)) if ids else []
    case_ids = [c['id'] for c in cases]
    edge_from = '''FROM cq_active_external_evidence e JOIN cq_active_sources s ON s.id=e.source_id
      WHERE e.case_id=ANY(%s)'''
    edge_total = db.one('SELECT count(*) n '+edge_from,(case_ids,))['n'] if case_ids else 0
    evidence = db.rows('''SELECT e.*,s.url source_url,s.title source_title,s.publisher,
      s.source_type,s.method,s.access_status,s.fetched_at,s.raw_sha256,s.text_sha256 '''+
      edge_from+' ORDER BY e.case_id,e.id LIMIT 200',(case_ids,)) if case_ids else []
    return {'article_id':aid,'current_article_version':article['version'],
      'claims':claims,'quantities':quantities,'cases':cases,'external_evidence':evidence,
      'pagination':{'offset':offset,'limit':limit,'total_claims':total,
        'next_offset':offset+len(claims) if offset+len(claims)<total else None,
        'cases_for_selected_claims':case_total,'cases_truncated':case_total>len(cases),
        'evidence_for_returned_cases':edge_total,'evidence_truncated':edge_total>len(evidence)},
      'basis':'保留的历史核验记录；排除已移除或隔离的声明、文档、证据和来源。状态按原记录返回，不代表本次重新核验；历史版本不能自动应用于当前正文。'}
