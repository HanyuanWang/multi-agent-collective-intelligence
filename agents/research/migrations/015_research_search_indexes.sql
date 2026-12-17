-- Retrieval joins must not scan the full authorship/affiliation evidence table.
CREATE INDEX research_entity_candidate_lookup ON research_entity_evidence(entity_id,candidate_id);
CREATE INDEX research_project_alias_lookup ON research_entity_evidence(candidate_id)
 WHERE evidence ? 'project_aliases';
CREATE INDEX research_organization_alias_lookup ON research_entities(id)
 WHERE entity_type='organization' AND identifiers ? 'search_alias_claims';
