BEGIN;
SET LOCAL search_path=xhs_venture;
ALTER TABLE verification_reads ALTER COLUMN transport_version SET DEFAULT 'field-verification-v2.2-audited-core';
CREATE TABLE IF NOT EXISTS financial_disclosure_anchors(
 anchor text PRIMARY KEY,event_id uuid NOT NULL REFERENCES investment_events,
 company_id uuid NOT NULL REFERENCES companies,source_id uuid NOT NULL REFERENCES verification_sources,
 round_signature text,observed_amount jsonb,created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS verification_worker_runs(
 id bigserial PRIMARY KEY,at timestamptz NOT NULL DEFAULT now(),status text NOT NULL,detail jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS backlog_fetch_runs(
 id bigserial PRIMARY KEY,note_id text NOT NULL REFERENCES raw_notes,job_id uuid NOT NULL REFERENCES collection_jobs,
 attempt_id uuid UNIQUE,at timestamptz NOT NULL DEFAULT now(),outcome text NOT NULL,characters int NOT NULL DEFAULT 0,error text);
INSERT INTO schema_migrations(name) VALUES('020_disclosure_anchors') ON CONFLICT DO NOTHING;
COMMIT;
