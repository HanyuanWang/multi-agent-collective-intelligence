CREATE TABLE bulk_snapshot_assets (
 id text PRIMARY KEY,source_manifest jsonb NOT NULL,archive_path text NOT NULL,
 partial_path text NOT NULL,archive_sha256 text,archive_bytes bigint NOT NULL DEFAULT 0,
 member_name text NOT NULL,member_uncompressed_bytes bigint,member_crc32 bigint,
 state text NOT NULL DEFAULT 'registered',downloaded_bytes bigint NOT NULL DEFAULT 0,
 download_etag text,error jsonb,verified_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE bulk_snapshot_scans (
 id text PRIMARY KEY REFERENCES pipeline_queue(id),snapshot_id text NOT NULL REFERENCES bulk_snapshot_assets(id),
 line_number bigint NOT NULL DEFAULT 0,batch_count integer NOT NULL DEFAULT 0,
 total_records bigint NOT NULL DEFAULT 0,matched_records bigint NOT NULL DEFAULT 0,
 unknown_date_records bigint NOT NULL DEFAULT 0,unparsed_records bigint NOT NULL DEFAULT 0,
 duplicate_records bigint NOT NULL DEFAULT 0,cursor jsonb NOT NULL DEFAULT '{}',state text NOT NULL DEFAULT 'queued',
 error jsonb,last_heartbeat timestamptz,completed_at timestamptz
);
CREATE TABLE bulk_snapshot_record_ids (
 snapshot_id text NOT NULL REFERENCES bulk_snapshot_assets(id),arxiv_id text NOT NULL,first_line bigint NOT NULL,
 PRIMARY KEY(snapshot_id,arxiv_id)
);
