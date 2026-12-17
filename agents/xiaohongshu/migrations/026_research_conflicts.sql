BEGIN;
SET LOCAL search_path=xhs_venture;
CREATE TABLE IF NOT EXISTS research_conflicts(id text PRIMARY KEY,claim_id text NOT NULL REFERENCES research_claims,left_source_id uuid NOT NULL REFERENCES verification_sources,right_source_id uuid NOT NULL REFERENCES verification_sources,left_observation jsonb NOT NULL,right_observation jsonb NOT NULL,status text NOT NULL,unresolved_fields jsonb NOT NULL,reason text NOT NULL,run_id text NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
INSERT INTO schema_migrations(name) VALUES('026_research_conflicts') ON CONFLICT DO NOTHING;
COMMIT;
