"""Read one author's existing evidence with bounded model context."""
import json,hashlib
from .weekly_scoring import reuse_scores

def read_context(conn,author_id):
    profile=conn.execute('SELECT * FROM author_profiles WHERE author_id=%s',(author_id,)).fetchone()
    if not profile:raise ValueError('Unknown author')
    identities=conn.execute("SELECT provider,external_id,status,evidence_id FROM author_identity_claims WHERE author_id=%s ORDER BY provider,external_id",(author_id,)).fetchall()
    fields=conn.execute('''SELECT DISTINCT ON(field_name) field_name,field_value,source_url,source_type,
      verification_status,quote,collected_at FROM author_field_observations WHERE author_id=%s
      AND verification_status IN ('source_supported','reviewed_existing','verified')
      ORDER BY field_name,collected_at DESC LIMIT 60''',(author_id,)).fetchall()
    papers=conn.execute('''SELECT p.paper_id,p.author_position,p.publication_status,c.title,c.canonical_url,
      c.metadata->>'doi' doi,c.metadata->>'arxiv_id' arxiv_id,left(c.metadata->>'abstract',1200) abstract
      FROM author_papers p JOIN research_candidates c ON c.id=p.paper_id
      WHERE p.author_id=%s AND p.binding_status='confirmed'
      ORDER BY p.updated_at DESC,p.paper_id LIMIT 5''',(author_id,)).fetchall()
    counts=conn.execute('''SELECT count(*) confirmed_bindings FROM author_papers
      WHERE author_id=%s AND binding_status='confirmed' ''',(author_id,)).fetchone()
    facts=conn.execute('''SELECT f.kind,f.value,f.verification_status,e.source_url,e.quote
      FROM author_facts f JOIN author_evidence e ON e.evidence_id=f.evidence_id
      WHERE f.author_id=%s ORDER BY f.updated_at DESC,f.fact_id LIMIT 30''',(author_id,)).fetchall()
    scores=reuse_scores(conn,author_id)
    result={'profile':profile,'identity_claims':identities,'fields':fields,'recent_confirmed_paper_sample':papers,
      'paper_counts':counts,'facts':facts,'existing_scores':scores,
      'missing_dimensions':[k for k,v in scores.items() if v['score_status']=='INSUFFICIENT_EVIDENCE'],
      'coverage_note':'Bounded existing-evidence context, not a complete history or new verification'}
    digest=hashlib.sha256(json.dumps(result,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
    return result,digest

def model_envelope(context,max_chars=18000):
    """Discard lower-priority samples explicitly; preserve identity and missing fields."""
    result=json.loads(json.dumps(context,ensure_ascii=False,default=str))
    result['truncated_sections']=[]
    for group in ('facts','fields','recent_confirmed_paper_sample'):
        for row in result.get(group,[]):
            if 'quote' in row:row['quote']=str(row['quote'])[:800]
    for group in ('facts','recent_confirmed_paper_sample','fields'):
        while len(json.dumps(result,ensure_ascii=False))>max_chars and result.get(group):
            result[group].pop()
            if group not in result['truncated_sections']:result['truncated_sections'].append(group)
    text=json.dumps(result,ensure_ascii=False)
    if len(text)>max_chars:raise ValueError('Identity and score context exceeds model budget')
    return text
