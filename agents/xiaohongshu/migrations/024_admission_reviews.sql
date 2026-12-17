BEGIN;
SET LOCAL search_path=xhs_venture;
CREATE TABLE IF NOT EXISTS financing_admission_reviews(id text PRIMARY KEY,event_id uuid REFERENCES investment_events,run_id text NOT NULL,source_id uuid REFERENCES verification_sources,field_results jsonb NOT NULL,scope text NOT NULL,checked_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS research_review_attempts(id text PRIMARY KEY,run_id text NOT NULL,claim_id text REFERENCES research_claims,provider text NOT NULL,query text NOT NULL,status text NOT NULL,result_path text NOT NULL,details jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS financing_review_attempts(run_id text NOT NULL,event_id uuid REFERENCES investment_events,company text NOT NULL,results jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(run_id,event_id));
INSERT INTO schema_migrations(name) VALUES('024_admission_reviews') ON CONFLICT DO NOTHING;
COMMIT;
