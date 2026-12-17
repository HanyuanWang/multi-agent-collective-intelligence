"""Model assertions become candidates until source text and role evidence agree."""
import hashlib,re

ROLES={'FOUNDER','COFOUNDER','EMPLOYEE','ADVISOR','RESEARCH_COLLABORATOR','UNKNOWN'}

def normalize(text):return ' '.join(str(text or '').casefold().split())

def assess_relation(claim,source,author_names,official_source=False):
    quote=claim.get('quote') or '';text=source.get('text') or '';reasons=[]
    role=claim.get('role','UNKNOWN')
    if role not in ROLES:reasons.append('unsupported_role')
    if not quote.strip() or quote not in text:reasons.append('quote_not_in_fetched_source')
    if not source.get('url') or not source.get('collected_at'):reasons.append('source_receipt_missing')
    q=normalize(quote)
    if not any(normalize(n) and re.search(r'(?<!\w)'+re.escape(normalize(n))+r'(?!\w)',q) for n in author_names):
        reasons.append('author_not_explicit_in_quote')
    company=normalize(claim.get('company_name'))
    if not company or company not in q:reasons.append('company_not_explicit_in_quote')
    # A quoted name and role keyword alone cannot establish grammatical subject,
    # identity, or whether the sentence denies the relationship.
    founder=role in {'FOUNDER','COFOUNDER'}
    if founder:
        if not official_source:reasons.append('official_relation_source_not_established')
        if not re.search(r'\b(?:co[- ]?)?founder\b|创始人|联合创始人|创办',q):reasons.append('founder_role_not_explicit')
        reasons.append('relationship_semantics_and_identity_review_required')
    return {'company_name':claim.get('company_name'),'role':role,
      'status':'STARTUP_CANDIDATE' if founder else 'STARTUP_RELATED' if not reasons and role!='UNKNOWN' else 'IDENTITY_UNCERTAIN',
      'verification_status':'needs_review' if reasons else 'source_supported',
      'review_reasons':reasons,'source_url':source.get('url'),'quote':quote,
      'collected_at':source.get('collected_at'),'source_sha256':hashlib.sha256(text.encode()).hexdigest(),
      'admit_to_company_library':False}

def confirmed_existing_relation(row):
    """Only existing reviewed founder relationships bypass new-candidate review."""
    return row.get('verification_status')=='verified' and row.get('relationship_type') in {'CONFIRMED_FOUNDER','CONFIRMED_COFOUNDER'} and bool(row.get('evidence_ids'))
