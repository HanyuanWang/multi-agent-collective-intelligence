BEGIN;
SET LOCAL search_path=xhs_venture;
ALTER TABLE candidate_events ADD COLUMN IF NOT EXISTS investment_event_id uuid REFERENCES investment_events;
ALTER TABLE candidate_events ADD COLUMN IF NOT EXISTS technology_event_id uuid REFERENCES technology_events;
ALTER TABLE verification_reads ADD COLUMN IF NOT EXISTS transport_version text NOT NULL DEFAULT 'legacy_v2';
ALTER TABLE verification_reads ALTER COLUMN transport_version SET DEFAULT 'field-verification-v2.1-public-reader';
INSERT INTO schema_migrations(name) VALUES('019_candidate_event_materialization') ON CONFLICT DO NOTHING;
COMMIT;
