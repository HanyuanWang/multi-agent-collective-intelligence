ALTER TABLE submission_census_scopes ADD COLUMN source_reference_missing_ids jsonb NOT NULL DEFAULT '[]';
ALTER TABLE submission_census_scopes ADD COLUMN post_reference_update_ids jsonb NOT NULL DEFAULT '[]';
ALTER TABLE submission_census_scopes ADD COLUMN reference_index_updated_at timestamptz;
ALTER TABLE submission_census_scopes ADD COLUMN last_reconciled_at timestamptz;
CREATE INDEX paper_normalization_updated_idx ON paper_index_state(normalized_at);
