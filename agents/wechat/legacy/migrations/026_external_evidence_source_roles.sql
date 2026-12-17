-- Roles belong to reviewed evidence edges, never globally to deduplicated raw files.
ALTER TABLE rq_external_evidence ADD COLUMN IF NOT EXISTS evidence_source_role text;
ALTER TABLE rq_external_evidence ADD CONSTRAINT rq_evidence_source_role_nonblank CHECK(evidence_source_role IS NULL OR evidence_source_role ~ '^[a-z][a-z0-9_]{0,79}$');
CREATE TABLE IF NOT EXISTS rq_source_role_backfills(
 id text PRIMARY KEY, run_id text NOT NULL, plan_sha256 text NOT NULL UNIQUE,
 plan jsonb NOT NULL, changed_edges integer NOT NULL, created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS rq_source_role_archive(
 change_id text PRIMARY KEY, backfill_id text NOT NULL REFERENCES rq_source_role_backfills(id),
 evidence_id text NOT NULL REFERENCES rq_external_evidence(id), case_id text NOT NULL REFERENCES rq_cases(id),
 import_id text NOT NULL REFERENCES rq_imports(id), packet_path text NOT NULL, packet_sha256 text NOT NULL,
 previous_role text, corrected_role text NOT NULL, physical_source_type text NOT NULL,
 before_row jsonb NOT NULL, after_row jsonb NOT NULL, exact_binding jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), UNIQUE(backfill_id,evidence_id));
CREATE OR REPLACE VIEW cq_active_external_evidence AS SELECT r.* FROM rq_external_evidence r WHERE NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type='EXTERNAL_EVIDENCE' AND s.record_id=r.id AND s.quality_status IN ('REMOVED','QUARANTINED'));
