-- Corpus audit is separate from factual truth. Raw articles and old verification cases are retained.
CREATE TABLE IF NOT EXISTS corpus_quality_runs(
 run_id text PRIMARY KEY,rule_version text NOT NULL,mode text NOT NULL,
 status text NOT NULL,started_at timestamptz NOT NULL DEFAULT now(),finished_at timestamptz,
 inventory_count integer NOT NULL DEFAULT 0,reviewed_count integer NOT NULL DEFAULT 0,
 counts jsonb NOT NULL DEFAULT '{}',snapshot_path text,snapshot_sha256 text,
 checkpoint jsonb NOT NULL DEFAULT '{}',error text NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS corpus_review_items(
 decision_id text PRIMARY KEY,run_id text NOT NULL REFERENCES corpus_quality_runs(run_id),
 record_type text NOT NULL,record_id text NOT NULL,record_sha256 text NOT NULL,
 quality_status text NOT NULL CHECK(quality_status IN ('ACTIVE','REMOVED','QUARANTINED')),
 reason_code text NOT NULL,reason text NOT NULL,checks jsonb NOT NULL DEFAULT '{}',
 reviewed_at timestamptz NOT NULL DEFAULT now(),UNIQUE(run_id,record_type,record_id));
CREATE TABLE IF NOT EXISTS corpus_record_archive(
 archive_id text PRIMARY KEY,decision_id text NOT NULL REFERENCES corpus_review_items(decision_id),
 record_type text NOT NULL,record_id text NOT NULL,record_sha256 text NOT NULL,
 full_row jsonb NOT NULL,snapshot_path text NOT NULL,archived_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS corpus_record_state(
 record_type text NOT NULL,record_id text NOT NULL,
 quality_status text NOT NULL CHECK(quality_status IN ('ACTIVE','REMOVED','QUARANTINED')),
 decision_id text NOT NULL REFERENCES corpus_review_items(decision_id),
 reason_code text NOT NULL,reason text NOT NULL,updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(record_type,record_id));
-- This is the formal evidence membership. Rejected records are physically removed here.
CREATE TABLE IF NOT EXISTS corpus_active_evidence(
 record_type text NOT NULL,record_id text NOT NULL,decision_id text NOT NULL REFERENCES corpus_review_items(decision_id),
 admitted_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(record_type,record_id));
CREATE INDEX IF NOT EXISTS corpus_review_run_type_idx ON corpus_review_items(run_id,record_type,quality_status);
CREATE INDEX IF NOT EXISTS corpus_state_status_idx ON corpus_record_state(quality_status,record_type);
CREATE INDEX IF NOT EXISTS corpus_archive_record_idx ON corpus_record_archive(record_type,record_id);
CREATE OR REPLACE VIEW cq_active_documents AS SELECT r.* FROM research_documents r WHERE NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type='DOCUMENT' AND s.record_id=r.id AND s.quality_status IN ('REMOVED','QUARANTINED'));
CREATE OR REPLACE VIEW cq_active_observations AS SELECT r.* FROM research_observations r WHERE NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type='OBSERVATION' AND s.record_id=r.id AND s.quality_status IN ('REMOVED','QUARANTINED'));
CREATE OR REPLACE VIEW cq_active_claims AS SELECT r.* FROM rq_claims r WHERE NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type='CLAIM' AND s.record_id=r.research_id AND s.quality_status IN ('REMOVED','QUARANTINED'));
CREATE OR REPLACE VIEW cq_active_quantities AS SELECT r.* FROM rq_quantities r WHERE NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type='QUANTITY' AND s.record_id=r.research_id AND s.quality_status IN ('REMOVED','QUARANTINED'));
CREATE OR REPLACE VIEW cq_active_facts AS SELECT r.* FROM facts r WHERE NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type='LEGACY_FACT' AND s.record_id=r.id AND s.quality_status IN ('REMOVED','QUARANTINED'));
CREATE OR REPLACE VIEW cq_active_sources AS SELECT r.* FROM rq_sources r WHERE NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type='EXTERNAL_SOURCE' AND s.record_id=r.id AND s.quality_status IN ('REMOVED','QUARANTINED'));
CREATE OR REPLACE VIEW cq_active_external_evidence AS SELECT r.* FROM rq_external_evidence r WHERE NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type='EXTERNAL_EVIDENCE' AND s.record_id=r.id AND s.quality_status IN ('REMOVED','QUARANTINED'));
CREATE OR REPLACE VIEW cq_active_citations AS SELECT r.* FROM research_citations r WHERE NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type='CITATION' AND s.record_id=r.id AND s.quality_status IN ('REMOVED','QUARANTINED'));
CREATE OR REPLACE VIEW cq_active_verification_links AS SELECT r.* FROM research_verification_links r WHERE NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type='VERIFICATION_LINK' AND s.record_id=r.id AND s.quality_status IN ('REMOVED','QUARANTINED'));
CREATE OR REPLACE VIEW cq_active_verification_sources AS SELECT r.* FROM verification_sources r WHERE NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type='LEGACY_SOURCE' AND s.record_id=r.id AND s.quality_status IN ('REMOVED','QUARANTINED'));
CREATE OR REPLACE VIEW cq_active_verification_evidence AS SELECT r.* FROM verification_evidence r WHERE NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type='LEGACY_EVIDENCE' AND s.record_id=r.id AND s.quality_status IN ('REMOVED','QUARANTINED'));
CREATE OR REPLACE VIEW cq_active_companies AS SELECT r.* FROM companies r WHERE NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type='COMPANY' AND s.record_id=r.id AND s.quality_status IN ('REMOVED','QUARANTINED'));
CREATE OR REPLACE VIEW cq_active_funding_events AS SELECT r.* FROM funding_events r WHERE NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type='FUNDING_EVENT' AND s.record_id=r.id AND s.quality_status IN ('REMOVED','QUARANTINED'));
CREATE OR REPLACE VIEW cq_active_people AS SELECT r.* FROM people r WHERE NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type='PERSON' AND s.record_id=r.id AND s.quality_status IN ('REMOVED','QUARANTINED'));
CREATE OR REPLACE VIEW industry_records AS SELECT * FROM cq_active_facts WHERE track='industry';
CREATE OR REPLACE VIEW startup_facts AS SELECT * FROM cq_active_facts WHERE track='startup';
CREATE OR REPLACE VIEW cq_active_cases AS SELECT r.* FROM rq_cases r WHERE NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type='CASE' AND s.record_id=r.id AND s.quality_status IN ('REMOVED','QUARANTINED'));
