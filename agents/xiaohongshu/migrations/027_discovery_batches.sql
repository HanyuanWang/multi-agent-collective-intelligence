BEGIN;
SET LOCAL search_path=xhs_venture;
CREATE TABLE IF NOT EXISTS discovery_batches (
 id uuid PRIMARY KEY,job_id uuid NOT NULL REFERENCES collection_jobs(id),batch_key text NOT NULL UNIQUE,
 batch_index integer NOT NULL CHECK(batch_index>=0),provider text NOT NULL,request_hash text NOT NULL,
 source_kind text NOT NULL,search_query text NOT NULL,status text NOT NULL DEFAULT 'PERSISTED',
 received_count integer NOT NULL,persisted_count integer NOT NULL DEFAULT 0,new_note_count integer NOT NULL DEFAULT 0,
 unresolved_count integer NOT NULL DEFAULT 0,checkpoint jsonb NOT NULL DEFAULT '{}',receipt jsonb NOT NULL DEFAULT '{}',
 committed_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS discovery_batch_items (
 batch_id uuid NOT NULL REFERENCES discovery_batches(id),ordinal integer NOT NULL,
 note_id text REFERENCES raw_notes(note_id),identity_status text NOT NULL,error_code text,
 public_metadata jsonb NOT NULL,protected_payload bytea NOT NULL,original_payload_sha256 text NOT NULL,
 PRIMARY KEY(batch_id,ordinal));
CREATE TABLE IF NOT EXISTS note_access_credentials (
 note_id text PRIMARY KEY REFERENCES raw_notes(note_id),protected_payload bytea NOT NULL,
 protected_by text NOT NULL DEFAULT 'WINDOWS_CURRENT_USER_DPAPI',credential_hash text NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS discovery_batches_job_idx ON discovery_batches(job_id,batch_index);
CREATE INDEX IF NOT EXISTS discovery_batch_items_note_idx ON discovery_batch_items(note_id);
CREATE OR REPLACE VIEW search_discoveries AS SELECT d.*,j.target AS search_query,d.observed_at AS search_time,
 'xiaohongshu'::text AS source_platform,j.id AS collection_job_id,j.kind AS discovery_kind,
 CASE WHEN j.kind='account' THEN j.target END AS source_account_id
 FROM discovery_records d JOIN collection_jobs j ON j.id=d.job_id;
INSERT INTO schema_migrations(name) VALUES('027_discovery_batches') ON CONFLICT DO NOTHING;
COMMIT;
