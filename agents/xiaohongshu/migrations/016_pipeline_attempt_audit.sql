BEGIN;
SET LOCAL search_path=xhs_venture;
ALTER TABLE pipeline_attempts ADD COLUMN IF NOT EXISTS legacy_attempt_id uuid UNIQUE;
CREATE INDEX IF NOT EXISTS candidate_events_subject_idx ON candidate_events(subject,note_id);
CREATE INDEX IF NOT EXISTS candidate_entities_note_idx ON candidate_entities(note_id,name);
CREATE INDEX IF NOT EXISTS pipeline_verifications_task_idx ON pipeline_verifications(task_id,source_url);
INSERT INTO schema_migrations(name) VALUES('016_pipeline_attempt_audit') ON CONFLICT DO NOTHING;
COMMIT;
