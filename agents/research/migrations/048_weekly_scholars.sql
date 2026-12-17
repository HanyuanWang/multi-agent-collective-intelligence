-- Additive migration. Apply only after backup; never replaces author tables.
CREATE TABLE IF NOT EXISTS weekly_scholar_jobs (
 job_id uuid PRIMARY KEY,
 batch_key text NOT NULL UNIQUE,
 target_count integer NOT NULL DEFAULT 20 CHECK(target_count BETWEEN 1 AND 20),
 status text NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','running','paused','retry_wait','completed','completed_with_gaps','failed')),
 requested_action text CHECK(requested_action IN ('pause','resume')),
 token_budget bigint NOT NULL CHECK(token_budget>0),
 tokens_reserved bigint NOT NULL DEFAULT 0 CHECK(tokens_reserved>=0),
 tokens_used bigint NOT NULL DEFAULT 0 CHECK(tokens_used>=0),
 config jsonb NOT NULL DEFAULT '{}',
 current_author_id uuid REFERENCES author_profiles(author_id),
 current_step text,
 lease_owner text, lease_expires_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now(),
 completed_at timestamptz,error jsonb
);
CREATE UNIQUE INDEX IF NOT EXISTS weekly_scholar_one_active
 ON weekly_scholar_jobs ((true)) WHERE status IN ('queued','running','retry_wait');
CREATE TABLE IF NOT EXISTS weekly_scholar_items (
 job_id uuid NOT NULL REFERENCES weekly_scholar_jobs(job_id),
 author_id uuid NOT NULL REFERENCES author_profiles(author_id),
 ordinal integer NOT NULL CHECK(ordinal>0),
 paper_id text NOT NULL,
 formal_publication_date date NOT NULL,
 selection_evidence jsonb NOT NULL,
 status text NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','running','paused','failed','completed','completed_with_gaps')),
 current_step text NOT NULL DEFAULT 'identity',
 checkpoint jsonb NOT NULL DEFAULT '{}',
 score_status jsonb NOT NULL DEFAULT '{}',
 startup_status text CHECK(startup_status IN ('FOUNDER_CONFIRMED','STARTUP_RELATED','STARTUP_CANDIDATE','NO_STARTUP_EVIDENCE','IDENTITY_UNCERTAIN')),
 startup_search_completed_at timestamptz,
 attempts integer NOT NULL DEFAULT 0,
 updated_at timestamptz NOT NULL DEFAULT now(), completed_at timestamptz,error jsonb,
 PRIMARY KEY(job_id,author_id),UNIQUE(job_id,ordinal),
 CHECK(status NOT IN ('completed','completed_with_gaps') OR startup_search_completed_at IS NOT NULL)
);
CREATE TABLE IF NOT EXISTS weekly_scholar_events (
 event_id bigserial PRIMARY KEY,job_id uuid NOT NULL REFERENCES weekly_scholar_jobs(job_id),
 author_id uuid REFERENCES author_profiles(author_id),step text NOT NULL,event_type text NOT NULL,
 details jsonb NOT NULL DEFAULT '{}',created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS weekly_scholar_events_job ON weekly_scholar_events(job_id,event_id);
CREATE TABLE IF NOT EXISTS weekly_scholar_model_calls (
 call_id uuid PRIMARY KEY,job_id uuid NOT NULL REFERENCES weekly_scholar_jobs(job_id),
 author_id uuid REFERENCES author_profiles(author_id),step text NOT NULL,
 request_fingerprint text NOT NULL,provider text NOT NULL,model text NOT NULL,
 status text NOT NULL CHECK(status IN ('reserved','running','succeeded','failed','usage_unknown')),
 reserved_tokens bigint NOT NULL CHECK(reserved_tokens>0),
 input_tokens bigint CHECK(input_tokens>=0),output_tokens bigint CHECK(output_tokens>=0),
 cost numeric CHECK(cost>=0),currency text,usage_source text,
 provider_request_id text,result_reference text,error jsonb,
 created_at timestamptz NOT NULL DEFAULT now(),finished_at timestamptz,
 UNIQUE(job_id,author_id,step,request_fingerprint),
 CHECK(cost IS NULL OR (currency IS NOT NULL AND usage_source IS NOT NULL))
);
