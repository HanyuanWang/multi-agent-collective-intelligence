BEGIN;
SET LOCAL search_path=xhs_venture;
ALTER TABLE companies ADD COLUMN IF NOT EXISTS merged_into uuid REFERENCES companies;
CREATE TABLE IF NOT EXISTS identity_audit(id bigserial PRIMARY KEY,company_id uuid REFERENCES companies,action text NOT NULL,evidence_id uuid NOT NULL REFERENCES evidence_records,details jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS daily_schedules(id bigserial PRIMARY KEY,kind text NOT NULL,target text NOT NULL,enabled boolean NOT NULL DEFAULT true,interval_seconds int NOT NULL DEFAULT 86400 CHECK(interval_seconds>=3600),next_run timestamptz NOT NULL DEFAULT now(),UNIQUE(kind,target));
CREATE UNIQUE INDEX IF NOT EXISTS one_active_collection ON collection_jobs(kind,target) WHERE status IN ('queued','running','blocked','retry','paused');
INSERT INTO schema_migrations(name) VALUES('002_identity_schedule') ON CONFLICT DO NOTHING;
COMMIT;
