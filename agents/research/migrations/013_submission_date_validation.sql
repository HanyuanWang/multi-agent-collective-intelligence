ALTER TABLE paper_index_state ADD COLUMN submission_date_status text NOT NULL DEFAULT 'unverified_source_claim';
ALTER TABLE paper_index_state ADD COLUMN submission_date_evidence jsonb NOT NULL DEFAULT '{}';
ALTER TABLE paper_index_state ADD COLUMN date_lower_bound date;
ALTER TABLE paper_index_state ADD COLUMN date_upper_bound date;
CREATE INDEX paper_date_validation_idx ON paper_index_state(submission_date_status,first_submitted_at);
