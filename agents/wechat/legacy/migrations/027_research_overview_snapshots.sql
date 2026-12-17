-- Append complete database-calculated statistics; failed refresh leaves prior rows intact.
CREATE TABLE IF NOT EXISTS rq_overview_snapshots(
 id text PRIMARY KEY,snapshot_key text NOT NULL,sql_fingerprint text NOT NULL,source_sha256 text NOT NULL,
 payload jsonb NOT NULL,payload_sha256 text NOT NULL,as_of timestamptz NOT NULL,computed_at timestamptz NOT NULL,
 expires_at timestamptz NOT NULL,job_id text NOT NULL UNIQUE REFERENCES jobs(id),created_at timestamptz NOT NULL DEFAULT now(),
 CHECK(jsonb_typeof(payload)='object' AND payload ? 'structure' AND payload ? 'quality' AND payload ? 'statistics_computation'),
 CHECK(computed_at>=as_of),CHECK(expires_at>as_of));
CREATE INDEX IF NOT EXISTS rq_overview_latest_complete_idx ON rq_overview_snapshots(snapshot_key,sql_fingerprint,as_of DESC,computed_at DESC,id DESC);
CREATE UNIQUE INDEX IF NOT EXISTS rq_overview_one_open_refresh_idx ON jobs ((payload->>'snapshot_key'),(payload->>'sql_fingerprint'))
 WHERE kind='research_quality_snapshot' AND status IN ('queued','running','retry_wait');

CREATE INDEX IF NOT EXISTS rq_overview_refresh_latest_job_idx ON jobs ((payload->>'snapshot_key'),(payload->>'sql_fingerprint'),created_at DESC,id DESC) WHERE kind='research_quality_snapshot';
