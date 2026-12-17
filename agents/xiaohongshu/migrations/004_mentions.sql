BEGIN;
SET LOCAL search_path=xhs_venture;
ALTER TABLE companies ADD COLUMN IF NOT EXISTS candidate_key text UNIQUE;
CREATE TABLE IF NOT EXISTS note_company_mentions(note_id text REFERENCES raw_notes,company_id uuid REFERENCES companies,quote text NOT NULL,PRIMARY KEY(note_id,company_id,quote));
INSERT INTO schema_migrations(name) VALUES('004_mentions') ON CONFLICT DO NOTHING;
COMMIT;
