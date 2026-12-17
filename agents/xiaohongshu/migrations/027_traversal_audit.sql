CREATE TABLE IF NOT EXISTS traversal_batches (
 id bigserial PRIMARY KEY, job_id uuid NOT NULL REFERENCES collection_jobs(id),
 observed_at timestamptz NOT NULL DEFAULT now(), batch_index integer NOT NULL,
 phase text NOT NULL, returned_count integer NOT NULL, new_job_notes integer NOT NULL,
 note_ids jsonb NOT NULL, target_start timestamptz, target_end timestamptz,
 coverage_status text NOT NULL DEFAULT 'PARTIAL_VISIBLE_SEARCH',
 CHECK(new_job_notes>=0), CHECK(returned_count>=0)
);
CREATE INDEX IF NOT EXISTS traversal_batches_job ON traversal_batches(job_id,observed_at);
