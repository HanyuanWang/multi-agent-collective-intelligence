-- Frozen quantitative cohorts, grouped finite source tasks, and native HTTP receipts.
-- Reading a source never marks a quantitative claim as factually verified.
CREATE TABLE IF NOT EXISTS qv_runs (
 run_id text PRIMARY KEY,cohort_sha256 text NOT NULL,cohort_path text NOT NULL,
 expected_count integer NOT NULL CHECK(expected_count>=0),status text NOT NULL DEFAULT 'FROZEN',
 metadata jsonb NOT NULL DEFAULT '{}',created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS qv_items (
 run_id text NOT NULL REFERENCES qv_runs(run_id),research_id text NOT NULL REFERENCES rq_claims(research_id),
 ordinal integer NOT NULL,original_status text NOT NULL,priority text NOT NULL,body_complete boolean NOT NULL,
 source_url text NOT NULL,source_snapshot jsonb NOT NULL,status text NOT NULL DEFAULT 'NEEDS_SOURCE',
 reviewed_outcome text,case_id text REFERENCES rq_cases(id),reviewed_at timestamptz,
 checkpoint jsonb NOT NULL DEFAULT '{}',updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(run_id,research_id),UNIQUE(run_id,ordinal));
CREATE TABLE IF NOT EXISTS qv_source_tasks (
 task_id text PRIMARY KEY,run_id text NOT NULL REFERENCES qv_runs(run_id),url text NOT NULL,
 source_role text NOT NULL CHECK(source_role IN ('ORIGINAL_ARTICLE','EXTERNAL_CANDIDATE')),
 status text NOT NULL DEFAULT 'QUEUED',attempts integer NOT NULL DEFAULT 0,max_attempts integer NOT NULL DEFAULT 2 CHECK(max_attempts BETWEEN 1 AND 3),
 available_at timestamptz NOT NULL DEFAULT now(),lease_until timestamptz,worker_token text,
 receipt_id text,last_error text NOT NULL DEFAULT '',blocked_state text NOT NULL DEFAULT '',
 checkpoint jsonb NOT NULL DEFAULT '{}',created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(run_id,url,source_role));
CREATE TABLE IF NOT EXISTS qv_source_item_links (
 task_id text NOT NULL REFERENCES qv_source_tasks(task_id),run_id text NOT NULL,research_id text NOT NULL,
 PRIMARY KEY(task_id,research_id),FOREIGN KEY(run_id,research_id) REFERENCES qv_items(run_id,research_id));
CREATE TABLE IF NOT EXISTS qv_http_receipts (
 receipt_id text PRIMARY KEY,task_id text NOT NULL REFERENCES qv_source_tasks(task_id),
 run_id text NOT NULL REFERENCES qv_runs(run_id),capture_method text NOT NULL CHECK(capture_method='quantitative-public-http-v1'),
 parser_version text NOT NULL,capture_mode text NOT NULL DEFAULT 'NEW_HTTP' CHECK(capture_mode IN ('NEW_HTTP','IMMUTABLE_PUBLIC_ARCHIVE')),
 channel_id text NOT NULL CHECK(channel_id IN ('verification_reads','local_processing')),
 requested_url text NOT NULL,final_url text,state text NOT NULL CHECK(state IN ('ADMITTED','READ','READ_FAILED','BLOCKED','UNSUPPORTED_FORMAT')),
 request_sent boolean DEFAULT false,admission jsonb NOT NULL,
 http_status integer,response_type text,started_at timestamptz NOT NULL DEFAULT clock_timestamp(),completed_at timestamptz,
 body_path text,body_sha256 text,decoded_sha256 text,parsed_text_sha256 text,
 envelope_path text,envelope_sha256 text,channel_event_id bigint REFERENCES channel_events(id),
 error_type text,error text,response_metadata jsonb NOT NULL DEFAULT '{}',
 original_article_id text,original_article_version integer,original_content_hash text,original_document_hash text,
 original_observed_at timestamptz,original_observation_id text,
 CHECK(state<>'READ' OR (http_status IS NOT NULL AND http_status=200 AND final_url IS NOT NULL AND completed_at IS NOT NULL
  AND body_path IS NOT NULL AND body_sha256 IS NOT NULL AND envelope_path IS NOT NULL AND envelope_sha256 IS NOT NULL
  AND parsed_text_sha256 IS NOT NULL AND ((capture_mode='NEW_HTTP' AND request_sent IS TRUE AND channel_id='verification_reads' AND channel_event_id IS NOT NULL)
 OR (capture_mode='IMMUTABLE_PUBLIC_ARCHIVE' AND request_sent IS FALSE AND channel_id='local_processing' AND original_article_id IS NOT NULL
  AND original_article_version IS NOT NULL AND original_content_hash IS NOT NULL AND original_document_hash IS NOT NULL AND original_observed_at IS NOT NULL)))));
CREATE INDEX IF NOT EXISTS qv_task_pending_idx ON qv_source_tasks(run_id,status,available_at);
CREATE INDEX IF NOT EXISTS qv_receipt_task_idx ON qv_http_receipts(task_id,started_at DESC);
CREATE INDEX IF NOT EXISTS qv_item_status_idx ON qv_items(run_id,status,priority,ordinal);CREATE TABLE IF NOT EXISTS qv_local_reviews (
 review_id text PRIMARY KEY,run_id text NOT NULL,research_id text NOT NULL,
 decision text NOT NULL CHECK(decision IN ('NON_FACTUAL_MEASUREMENT','INVALID_COMPOUND_EXTRACTION','METRIC_ROLE_CORRECTED','UNRESOLVED_NEEDS_PRIMARY')),
 reason text NOT NULL,original_value jsonb,corrected_value jsonb,
 original_evidence text NOT NULL,full_context text NOT NULL,evidence_location jsonb NOT NULL,
 review_path text NOT NULL,review_file_sha256 text NOT NULL,original_snapshot_sha256 text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY(run_id,research_id) REFERENCES qv_items(run_id,research_id));
CREATE INDEX IF NOT EXISTS qv_local_reviews_claim_idx ON qv_local_reviews(run_id,research_id,created_at DESC);