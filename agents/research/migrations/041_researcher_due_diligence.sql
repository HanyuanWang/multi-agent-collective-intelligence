CREATE TABLE IF NOT EXISTS researcher_dd_runs (
 run_id uuid PRIMARY KEY, author_id uuid NOT NULL REFERENCES author_profiles(author_id),
 status text NOT NULL CHECK(status IN ('active','completed_with_gaps','completed','failed')),
 stage text NOT NULL DEFAULT 'local_profile', checkpoint jsonb NOT NULL DEFAULT '{}',
 started_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 completed_at timestamptz, error text
);
-- Explicitly serialize investigations globally; no silent batch expansion.
CREATE UNIQUE INDEX IF NOT EXISTS researcher_dd_one_active ON researcher_dd_runs ((true)) WHERE status='active';
CREATE INDEX IF NOT EXISTS researcher_dd_author_runs ON researcher_dd_runs(author_id,started_at DESC);
CREATE TABLE IF NOT EXISTS researcher_dd_events (
 event_id bigserial PRIMARY KEY, run_id uuid NOT NULL REFERENCES researcher_dd_runs(run_id),
 stage text NOT NULL, details jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS researcher_dd_reports (
 run_id uuid PRIMARY KEY REFERENCES researcher_dd_runs(run_id),author_id uuid NOT NULL REFERENCES author_profiles(author_id),
 document jsonb NOT NULL, acceptance_status text NOT NULL CHECK(acceptance_status IN ('passed','partial')),
 content_sha256 text NOT NULL, published_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS researcher_dd_latest_report ON researcher_dd_reports(author_id,published_at DESC);
CREATE TABLE IF NOT EXISTS researcher_dd_claims (
 run_id uuid NOT NULL REFERENCES researcher_dd_runs(run_id),field_key text NOT NULL,
 value jsonb NOT NULL, verification_status text NOT NULL CHECK(verification_status IN ('verified','partial','insufficient','conflict')),
 evidence_ids uuid[] NOT NULL DEFAULT '{}',updated_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(run_id,field_key)
);
CREATE TABLE IF NOT EXISTS researcher_dd_paper_reviews (
 run_id uuid NOT NULL REFERENCES researcher_dd_runs(run_id),review_key text NOT NULL,
 paper_id text REFERENCES research_candidates(id),document jsonb NOT NULL,PRIMARY KEY(run_id,review_key)
);
CREATE TABLE IF NOT EXISTS researcher_dd_scores (
 run_id uuid NOT NULL REFERENCES researcher_dd_runs(run_id),metric_name text NOT NULL,
 score numeric CHECK(score BETWEEN 0 AND 100),scoring_version text NOT NULL,
 evidence_ids uuid[] NOT NULL,confidence numeric NOT NULL CHECK(confidence BETWEEN 0 AND 1),
 explanation text NOT NULL,missing_data_status text NOT NULL,evaluated_at timestamptz NOT NULL,
 PRIMARY KEY(run_id,metric_name)
);
