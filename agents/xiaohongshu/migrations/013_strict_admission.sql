BEGIN;
SET LOCAL search_path=xhs_venture;
CREATE TABLE IF NOT EXISTS note_admission(note_id text PRIMARY KEY REFERENCES raw_notes(note_id),status text NOT NULL DEFAULT 'pending_extraction',reason text NOT NULL,policy_version text NOT NULL,updated_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS strict_lead_candidates(id uuid PRIMARY KEY, candidate_key text UNIQUE NOT NULL,note_id text NOT NULL REFERENCES raw_notes(note_id),subject text NOT NULL,kind text NOT NULL,quote text NOT NULL,fields jsonb NOT NULL,status text NOT NULL DEFAULT 'pending_verification',verification jsonb NOT NULL DEFAULT '{}',verified_source_id uuid REFERENCES verification_sources(id),created_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS strict_lead_status ON strict_lead_candidates(status,created_at);
CREATE TABLE IF NOT EXISTS lead_publications(candidate_id uuid PRIMARY KEY REFERENCES strict_lead_candidates(id),company_id uuid REFERENCES companies(id),investment_event_id uuid REFERENCES investment_events(id),source_id uuid NOT NULL REFERENCES verification_sources(id),published_at timestamptz NOT NULL DEFAULT now());
INSERT INTO schema_migrations(name) VALUES('013_strict_admission') ON CONFLICT DO NOTHING;
COMMIT;