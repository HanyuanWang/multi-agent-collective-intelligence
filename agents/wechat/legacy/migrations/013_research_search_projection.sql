-- Additive search projection; immutable source/analysis/observations retained.
ALTER TABLE research_documents ADD COLUMN IF NOT EXISTS search_text text NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS research_verification_observation_idx ON research_verification_links(observation_id,status);
CREATE INDEX IF NOT EXISTS research_observation_year_document_idx ON research_observations(data_year,document_id);
