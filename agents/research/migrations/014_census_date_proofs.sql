ALTER TABLE submission_census_scopes ADD COLUMN date_unverified_ids jsonb NOT NULL DEFAULT '[]';
ALTER TABLE submission_census_scopes ADD COLUMN scope_mismatch_ids jsonb NOT NULL DEFAULT '[]';
