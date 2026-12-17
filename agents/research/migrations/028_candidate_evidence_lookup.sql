-- Direct evidence retrieval retains every candidate relation and prior version.
CREATE INDEX IF NOT EXISTS research_entity_candidate_direct ON research_entity_evidence (candidate_id);
