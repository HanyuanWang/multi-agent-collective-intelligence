CREATE TABLE coverage_acceptance_reports (
 id text PRIMARY KEY,campaign_id text NOT NULL REFERENCES historical_campaigns(id),
 task_id text REFERENCES pipeline_queue(id),acceptance_scope text NOT NULL,
 state text NOT NULL CHECK(state IN ('collecting','failed_gaps','verified')),
 report jsonb NOT NULL,report_sha256 text NOT NULL,artifact_path text NOT NULL,
 artifact_status text NOT NULL DEFAULT 'pending' CHECK(artifact_status IN ('pending','written')),
 created_at timestamptz NOT NULL DEFAULT now(),artifact_written_at timestamptz
);
CREATE INDEX coverage_acceptance_latest ON coverage_acceptance_reports(campaign_id,created_at DESC);
