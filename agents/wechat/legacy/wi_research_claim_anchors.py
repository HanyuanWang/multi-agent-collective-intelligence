"""Persistent claim anchors use existing immutable claims, including withdrawn rows.

A reanalysis creates new observation IDs; it must not bypass the original claim's
review by creating a new claim ID. No outcome is copied to another observation.
"""
import hashlib,json,re
from wi_industry_store import digest
IMMUTABLE_CLAIM_CURRENT_MATCH="""current.identity_key=d.identity_key
 AND current.source_article_id=d.source_article_id AND d.source_article_id=q.article_id
 AND current.source_version=d.source_version AND d.source_version=q.article_version
 AND NULLIF(d.provenance->>'source_content_hash','') IS NOT NULL
 AND current.provenance->>'source_content_hash'=d.provenance->>'source_content_hash'
 AND NULLIF(d.provenance->>'article_document_hash','') IS NOT NULL
 AND current.provenance->>'article_document_hash'=d.provenance->>'article_document_hash'
 AND q.evidence_location->>'article_content_hash'=d.provenance->>'source_content_hash'
 AND q.evidence_location->>'article_document_sha256'=d.provenance->>'article_document_hash'"""

class ClaimAnchorAlreadyExists(ValueError):
    def __init__(self,anchor):
        self.anchor=anchor;self.existing_research_id=anchor['research_id']
        super().__init__('Immutable claim anchor already exists: '+self.existing_research_id+
          '; a new observation cannot create or inherit another claim/outcome')

def _alias(value):
    if not isinstance(value,str) or not re.fullmatch('[a-zA-Z_][a-zA-Z0-9_]*',value):
        raise ValueError('Internal SQL alias invalid')
    return value

def immutable_document_match_sql(claim='q',source_document='d',target_document='current'):
    aliases={'q':_alias(claim),'d':_alias(source_document),'current':_alias(target_document)}
    return re.sub(r'\b(q|d|current)\.',lambda m:aliases[m.group(1)]+'.',IMMUTABLE_CLAIM_CURRENT_MATCH)

def anchor_match_sql(claim='q',source_document='d',target_document='current',old_observation='original_o',new_observation='o'):
    q,d,t,old,new=map(_alias,(claim,source_document,target_document,old_observation,new_observation))
    start=f"CASE WHEN {q}.evidence_location->>'character_start' ~ '^[0-9]{{1,12}}$' THEN ({q}.evidence_location->>'character_start')::bigint END"
    end=f"CASE WHEN {q}.evidence_location->>'character_end' ~ '^[0-9]{{1,12}}$' THEN ({q}.evidence_location->>'character_end')::bigint END"
    return immutable_document_match_sql(q,d,t)+f"""
 AND {q}.document_id={d}.id AND {q}.observation_id={old}.id AND {old}.document_id={d}.id
 AND {new}.document_id={t}.id
 AND {q}.original_evidence={old}.quote AND {old}.quote={new}.quote
 AND {q}.research_type={old}.field AND {old}.field={new}.field
 AND {old}.paragraph_id={new}.paragraph_id
 AND {q}.evidence_location->>'paragraph_id'={old}.paragraph_id
 AND ({old}.data->>'raw_value') IS NOT DISTINCT FROM ({new}.data->>'raw_value')
 AND {q}.evidence_location->>'quote_sha256'=encode(sha256(convert_to({new}.quote,'UTF8')),'hex')
 AND NULLIF({q}.evidence_location->>'paragraph_sha256','') IS NOT NULL
 AND ({start})>=0 AND ({end})-({start})=char_length({new}.quote)"""

def not_previously_anchored_sql(target_document='current',target_observation='o'):
    target_document=_alias(target_document);target_observation=_alias(target_observation)
    return """NOT EXISTS(SELECT 1 FROM rq_claims prior_q
 JOIN research_documents prior_d ON prior_d.id=prior_q.document_id
 JOIN research_observations prior_o ON prior_o.id=prior_q.observation_id
 WHERE """+anchor_match_sql('prior_q','prior_d',target_document,'prior_o',target_observation)+')'

FIND_SQL="""SELECT q.research_id,q.observation_id,q.document_id,q.verification_status,
 cs.quality_status,cs.reason_code,
 latest.reviewed_outcome,latest.reviewed_at
 FROM research_observations o JOIN research_documents target ON target.id=o.document_id
 JOIN rq_claims q ON true JOIN research_documents d ON d.id=q.document_id
 JOIN research_observations original_o ON original_o.id=q.observation_id
 LEFT JOIN corpus_record_state cs ON cs.record_type='CLAIM' AND cs.record_id=q.research_id
 LEFT JOIN LATERAL (
 SELECT outcome reviewed_outcome,reviewed_at FROM (
   SELECT outcome,created_at reviewed_at FROM rq_cases WHERE research_id=q.research_id
   UNION ALL SELECT decision,created_at FROM qv_local_reviews WHERE research_id=q.research_id
 ) actual ORDER BY reviewed_at DESC LIMIT 1
 ) latest ON true
 WHERE o.id=%s AND """+anchor_match_sql('q','d','target','original_o','o')+"""
 ORDER BY latest.reviewed_at DESC NULLS LAST,q.created_at DESC,q.research_id"""

def find_existing_claim_anchor(observation_id,conn):
    """Pure read, any old quality state; latest actual review wins, never prefer P."""
    rows=conn.execute(FIND_SQL,(observation_id,)).fetchall()
    return rows[0] if rows else None

def guard_claim_creation(observation_id,prepared_location,conn):
    """Inside the caller's transaction; lock before find/insert prevents races.

    Same observation: return its immutable existing ID without updating its review.
    Another observation at the exact old anchor: raise with the old ID; no P
    broadcasting, resurrection, mutation, or re-creation of any reviewed outcome.
    Unrelated field, value, paragraph, article or version: return None.
    """
    target=conn.execute("""SELECT o.id,o.document_id,o.paragraph_id,o.quote,o.field,
      o.data->>'raw_value' canonical_literal,d.identity_key,d.source_article_id,d.source_version,d.provenance
      FROM research_observations o JOIN research_documents d ON d.id=o.document_id WHERE o.id=%s""",(observation_id,)).fetchone()
    if not target:raise LookupError('Claim anchor observation missing')
    expected_quote_sha=hashlib.sha256(target['quote'].encode()).hexdigest()
    if prepared_location.get('quote_sha256')!=expected_quote_sha or prepared_location.get('paragraph_id')!=target['paragraph_id']:
        raise ValueError('Prepared claim anchor quote/paragraph mismatch')
    provenance=target['provenance'];content=provenance.get('source_content_hash');document=provenance.get('article_document_hash')
    for field,expected in [('article_content_hash',content),('article_document_sha256',document)]:
        if expected and prepared_location.get(field)!=expected:raise ValueError('Prepared claim anchor immutable hash mismatch')
    # The immutable article/version and actual prepared hashes remain part of
    # the lock even for legacy provenance gaps. Such gaps never authorize reuse.
    key=digest(['immutable-claim-anchor-1',target['identity_key'],target['source_article_id'],
      target['source_version'],prepared_location.get('article_content_hash'),prepared_location.get('article_document_sha256'),
      target['paragraph_id'],expected_quote_sha,target['field'],target['canonical_literal']])
    conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('rq-immutable-claim-anchor:'+key,))
    own=conn.execute('SELECT research_id FROM rq_claims WHERE observation_id=%s',(observation_id,)).fetchone()
    if own:return own['research_id']
    anchor=find_existing_claim_anchor(observation_id,conn)
    if anchor:raise ClaimAnchorAlreadyExists(anchor)
    return None
