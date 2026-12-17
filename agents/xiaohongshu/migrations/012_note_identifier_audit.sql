BEGIN;
SET LOCAL search_path=xhs_venture;
CREATE TABLE IF NOT EXISTS note_identifier_corrections(old_note_id text PRIMARY KEY,new_note_id text NOT NULL REFERENCES raw_notes(note_id),reason text NOT NULL,snapshot_path text NOT NULL,corrected_at timestamptz NOT NULL DEFAULT now());
INSERT INTO schema_migrations(name) VALUES('012_note_identifier_audit') ON CONFLICT DO NOTHING;
COMMIT;
