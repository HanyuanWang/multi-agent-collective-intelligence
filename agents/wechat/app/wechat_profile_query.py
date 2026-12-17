"""Shared SQL projection for current YX-AI classifications (company alias c)."""

CURRENT_SECTOR = """(SELECT p.primary_sector
 FROM wechat_agent_business.company_llm_profiles p
 JOIN wechat_agent_business.company_llm_profile_versions v ON v.version_id=p.version_id
 WHERE p.company_id=c.company_id AND v.rolled_back_at IS NULL
 AND p.classification_version='YX-AI-1.0'
 AND p.classification_status='SOURCE_REPORTED'
 AND v.source_snapshot->'company'->>'standard_name'=c.standard_name
 AND jsonb_array_length(v.source_snapshot->'selection'->'articles')>0
 AND (
   (p.profile->>'source_scope' IS DISTINCT FROM 'EXACT_SAVED_EXCERPTS_ONLY'
    AND NOT EXISTS (
      SELECT 1 FROM jsonb_array_elements(v.source_snapshot->'selection'->'articles') src
      LEFT JOIN articles a ON a.id=src->>'id'
      WHERE a.id IS NULL OR a.content_hash IS DISTINCT FROM src->>'content_hash'
         OR a.integrity_status NOT IN ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL')
         OR a.integrity_status IS NULL))
   OR
   (p.profile->>'source_scope'='EXACT_SAVED_EXCERPTS_ONLY'
    AND jsonb_array_length(coalesce(p.profile->'classification_evidence','[]'::jsonb))>0
    AND NOT EXISTS (
      SELECT 1 FROM jsonb_array_elements(v.source_snapshot->'selection'->'articles') src
      LEFT JOIN articles a ON a.id=src->>'id'
      WHERE a.id IS NULL OR a.content_hash IS DISTINCT FROM src->>'content_hash'
         OR a.integrity_status IS DISTINCT FROM src->>'integrity_status'
         OR EXISTS (
           SELECT 1 FROM jsonb_array_elements(
             coalesce(src->'identity_contexts','[]'::jsonb) || coalesce(src->'evidence_quotes','[]'::jsonb)
           ) excerpt
           WHERE substring(a.document->>'markdown' FROM (excerpt->>'start_offset')::int+1
                 FOR (excerpt->>'end_offset')::int-(excerpt->>'start_offset')::int)
                 IS DISTINCT FROM excerpt->>'quote')))))"""
