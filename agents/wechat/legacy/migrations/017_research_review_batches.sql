ALTER TABLE rq_cases ADD COLUMN IF NOT EXISTS review_sequence bigserial;
ALTER TABLE rq_cases ADD COLUMN IF NOT EXISTS parent_case_id text REFERENCES rq_cases(id);
ALTER TABLE rq_cases ADD COLUMN IF NOT EXISTS batch_id text;
CREATE UNIQUE INDEX IF NOT EXISTS rq_case_review_sequence_idx ON rq_cases(review_sequence);
CREATE INDEX IF NOT EXISTS rq_case_current_idx ON rq_cases(research_id,review_sequence DESC);
CREATE INDEX IF NOT EXISTS rq_case_parent_idx ON rq_cases(parent_case_id);
ALTER TABLE rq_verification_backlog ADD COLUMN IF NOT EXISTS assigned_batch text;
ALTER TABLE rq_verification_backlog ADD COLUMN IF NOT EXISTS lease_until timestamptz;
CREATE INDEX IF NOT EXISTS rq_backlog_batch_lease_idx ON rq_verification_backlog(assigned_batch,lease_until);
