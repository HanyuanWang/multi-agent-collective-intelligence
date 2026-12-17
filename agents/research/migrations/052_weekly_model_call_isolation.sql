-- Preserve unknown usage; isolate a failed call only after explicit review.
CREATE TABLE IF NOT EXISTS weekly_model_call_isolations (
 call_id uuid PRIMARY KEY REFERENCES weekly_scholar_model_calls(call_id),
 job_id uuid NOT NULL REFERENCES weekly_scholar_jobs(job_id),
 reason text NOT NULL,
 evidence jsonb NOT NULL,
 isolated_at timestamptz NOT NULL DEFAULT now(),
 CHECK(length(reason)>10),
 CHECK(jsonb_typeof(evidence)='object')
);
ALTER TABLE weekly_scholar_model_calls ADD COLUMN IF NOT EXISTS attempt_no integer NOT NULL DEFAULT 1;
ALTER TABLE weekly_scholar_model_calls DROP CONSTRAINT IF EXISTS weekly_scholar_model_calls_job_id_author_id_step_request_fi_key;
CREATE UNIQUE INDEX IF NOT EXISTS weekly_model_call_attempt_unique
 ON weekly_scholar_model_calls(job_id,author_id,step,request_fingerprint,attempt_no);
