CREATE TABLE IF NOT EXISTS corpus_review_jobs (
 id uuid PRIMARY KEY, batch_id text NOT NULL REFERENCES external_review_batches,
 note_id text NOT NULL REFERENCES raw_notes, body_hash text NOT NULL,
 state text NOT NULL DEFAULT 'queued', priority int NOT NULL DEFAULT 50,
 search_attempts int NOT NULL DEFAULT 0, review_attempts int NOT NULL DEFAULT 0,
 lease_until timestamptz, next_run timestamptz NOT NULL DEFAULT now(),
 input_snapshot jsonb, search_result jsonb, source_ids jsonb NOT NULL DEFAULT '[]',
 result_id uuid, error text, created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(), UNIQUE(batch_id,note_id,body_hash)
);
CREATE INDEX IF NOT EXISTS corpus_review_jobs_ready ON corpus_review_jobs(state,next_run,priority);
CREATE TABLE IF NOT EXISTS corpus_review_attempts (
 id uuid PRIMARY KEY, batch_id text NOT NULL REFERENCES external_review_batches,
 stage text NOT NULL, job_ids jsonb NOT NULL, input jsonb NOT NULL,
 status text NOT NULL DEFAULT 'running', output jsonb, error text,
 started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz
);
CREATE TABLE IF NOT EXISTS corpus_review_source_reads (
 id bigserial PRIMARY KEY, job_id uuid NOT NULL REFERENCES corpus_review_jobs,
 url text NOT NULL, status text NOT NULL, source_id uuid REFERENCES verification_sources,
 error text, at timestamptz NOT NULL DEFAULT now(), UNIQUE(job_id,url)
);
CREATE TABLE IF NOT EXISTS corpus_review_results (
 id uuid PRIMARY KEY, job_id uuid NOT NULL REFERENCES corpus_review_jobs,
 model_call_id uuid NOT NULL REFERENCES model_calls, input_hash text NOT NULL,
 disposition text NOT NULL, checks jsonb NOT NULL, unmodeled_claims jsonb NOT NULL,
 explanation text NOT NULL, model_output jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
