BEGIN;
SET LOCAL search_path=xhs_venture;
ALTER TABLE note_analysis ADD COLUMN IF NOT EXISTS model_result jsonb;
INSERT INTO schema_migrations(name) VALUES('005_model_review') ON CONFLICT DO NOTHING;
COMMIT;
