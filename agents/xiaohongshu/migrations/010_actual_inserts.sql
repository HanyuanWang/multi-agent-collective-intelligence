BEGIN;
SET LOCAL search_path=xhs_venture;
ALTER TABLE collection_jobs ADD COLUMN IF NOT EXISTS inserted_count int NOT NULL DEFAULT 0;
UPDATE collection_jobs j SET inserted_count=1 WHERE kind='detail' AND EXISTS(SELECT 1 FROM job_logs l WHERE l.job_id=j.id AND l.status='stored' AND l.detail LIKE '%"storage": "stored"%');
INSERT INTO schema_migrations(name) VALUES('010_actual_inserts') ON CONFLICT DO NOTHING;
COMMIT;
