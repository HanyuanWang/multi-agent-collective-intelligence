CREATE TABLE historical_campaigns (
 id text PRIMARY KEY, identity_key text UNIQUE NOT NULL, target_start date NOT NULL, target_end date NOT NULL,
 harvest_cutoff date NOT NULL, earliest_datestamp date NOT NULL, config jsonb NOT NULL,
 discovery jsonb NOT NULL, status text NOT NULL DEFAULT 'running', created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE historical_partitions (
 id text PRIMARY KEY, campaign_id text NOT NULL REFERENCES historical_campaigns(id),
 identity_key text UNIQUE NOT NULL, category text NOT NULL, scope_type text NOT NULL,
 set_spec text NOT NULL, metadata_prefix text NOT NULL, start_datestamp date NOT NULL, end_datestamp date,
 partition_kind text NOT NULL DEFAULT 'historical', state text NOT NULL DEFAULT 'queued', cursor jsonb NOT NULL DEFAULT '{}',
 pages integer NOT NULL DEFAULT 0, records_seen bigint NOT NULL DEFAULT 0, target_records bigint NOT NULL DEFAULT 0,
 unmatched_records bigint NOT NULL DEFAULT 0, parse_failures integer NOT NULL DEFAULT 0, deleted_records bigint NOT NULL DEFAULT 0,
 source_total bigint, denominator_basis text NOT NULL DEFAULT 'source_total_not_provided',
 retry_count integer NOT NULL DEFAULT 0, token_restarts integer NOT NULL DEFAULT 0,
 next_run_at timestamptz NOT NULL DEFAULT now(), heartbeat timestamptz, claimed_by text, error jsonb,
 first_response_date timestamptz,last_response_date timestamptz,
 pagination_complete boolean NOT NULL DEFAULT false, created_at timestamptz NOT NULL DEFAULT now(),completed_at timestamptz
);
CREATE INDEX history_partition_queue ON historical_partitions(partition_kind,state,next_run_at);
CREATE TABLE harvest_pages (
 id text PRIMARY KEY, partition_id text NOT NULL REFERENCES historical_partitions(id), page_key text NOT NULL,
 request_cursor jsonb NOT NULL, next_cursor jsonb NOT NULL, exhausted boolean NOT NULL,
 raw_sha256 text NOT NULL, raw_path text NOT NULL, source_url text NOT NULL, response_date timestamptz,
 record_count integer NOT NULL, matching_count integer NOT NULL, unparsed jsonb NOT NULL,
 deleted jsonb NOT NULL, coverage jsonb NOT NULL, acquired_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(partition_id,page_key)
);
CREATE TABLE pipeline_queue (
 id text PRIMARY KEY, role text NOT NULL, kind text NOT NULL, identity_key text UNIQUE NOT NULL,
 payload jsonb NOT NULL, state text NOT NULL DEFAULT 'queued', cursor jsonb NOT NULL DEFAULT '{}',
 retry_count integer NOT NULL DEFAULT 0, next_run_at timestamptz NOT NULL DEFAULT now(),
 heartbeat timestamptz, claimed_by text,error jsonb,created_at timestamptz NOT NULL DEFAULT now(),completed_at timestamptz
);
CREATE INDEX pipeline_queue_claim ON pipeline_queue(role,state,next_run_at);
CREATE TABLE pipeline_events (
 id bigserial PRIMARY KEY, task_id text NOT NULL, role text NOT NULL, stage text NOT NULL,
 state text NOT NULL, details jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE paper_topics (
 candidate_id text NOT NULL REFERENCES research_candidates(id), version_id text NOT NULL REFERENCES candidate_versions(id),
 topic_id text NOT NULL, topic_path jsonb NOT NULL, label text NOT NULL, basis jsonb NOT NULL,
 status text NOT NULL, rule_version text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(candidate_id,version_id,topic_id,rule_version)
);
CREATE TABLE paper_index_state (
 candidate_id text PRIMARY KEY REFERENCES research_candidates(id), first_submitted_at date,
 latest_version_at timestamptz, target_membership text NOT NULL, relevance text NOT NULL,
 normalization_status text NOT NULL, layer text NOT NULL DEFAULT 'L1', source_page_id text REFERENCES harvest_pages(id),
 last_synced_at timestamptz NOT NULL DEFAULT now(), policy_version text NOT NULL
 ,priority_score integer NOT NULL DEFAULT 0
);
CREATE INDEX paper_index_date ON paper_index_state(first_submitted_at,relevance);
CREATE TABLE incremental_harvests (
 id text PRIMARY KEY, campaign_id text NOT NULL REFERENCES historical_campaigns(id), category text NOT NULL,
 scope_type text NOT NULL,set_spec text NOT NULL,metadata_prefix text NOT NULL,
 active_partition_id text REFERENCES historical_partitions(id),
 next_due_at timestamptz NOT NULL DEFAULT now(),last_response_date timestamptz,last_success_at timestamptz,
 interval_seconds integer NOT NULL DEFAULT 86400, UNIQUE(campaign_id,set_spec,metadata_prefix)
);
CREATE TABLE coverage_audits (
 id text PRIMARY KEY,campaign_id text NOT NULL REFERENCES historical_campaigns(id), category text NOT NULL,
 sample_start date NOT NULL,sample_end date NOT NULL,state text NOT NULL DEFAULT 'queued',
 source_total integer,source_ids jsonb NOT NULL DEFAULT '[]',missing_ids jsonb NOT NULL DEFAULT '[]',
 cursor jsonb NOT NULL DEFAULT '{}',source_evidence jsonb NOT NULL DEFAULT '[]',
 checked_at timestamptz,error jsonb,UNIQUE(campaign_id,category,sample_start,sample_end)
);
CREATE TABLE source_capabilities (
 id text PRIMARY KEY,config jsonb NOT NULL,states jsonb NOT NULL,last_success_at timestamptz,
 history_coverage jsonb NOT NULL DEFAULT '{}',last_failure jsonb,updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE budget_windows (
 role text PRIMARY KEY,window_start date NOT NULL DEFAULT CURRENT_DATE,used integer NOT NULL DEFAULT 0,
 daily_limit integer NOT NULL,next_reset_at timestamptz NOT NULL DEFAULT date_trunc('day',now())+interval '1 day'
);
ALTER TABLE research_jobs ADD COLUMN processing_role text;
ALTER TABLE research_jobs ADD COLUMN claimed_by text;
