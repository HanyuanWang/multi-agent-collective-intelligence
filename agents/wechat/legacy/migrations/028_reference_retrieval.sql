-- Additive reference retrieval service; existing articles/evidence remain authoritative.
CREATE TABLE IF NOT EXISTS research_topics(
 topic_id text PRIMARY KEY,topic_name text NOT NULL,aliases jsonb NOT NULL DEFAULT '[]',
 english_terms jsonb NOT NULL DEFAULT '[]',subtopics jsonb NOT NULL DEFAULT '[]',
 related_topics jsonb NOT NULL DEFAULT '[]',negative_terms jsonb NOT NULL DEFAULT '[]',
 updated_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS trusted_sources(
 source_id text PRIMARY KEY REFERENCES sources(id),official_name text NOT NULL,
 account_identifier text NOT NULL DEFAULT '',verified_profile jsonb NOT NULL DEFAULT '{}',
 publisher_type text NOT NULL DEFAULT 'UNCONFIRMED',subject_domains jsonb NOT NULL DEFAULT '[]',
 identity_verified boolean NOT NULL DEFAULT false,identity_evidence_url text NOT NULL DEFAULT '',
 source_tier text NOT NULL DEFAULT 'UNVERIFIED',last_checked_at timestamptz,
 updated_at timestamptz NOT NULL DEFAULT now(),
 CHECK(NOT identity_verified OR (account_identifier<>'' AND identity_evidence_url<>'' AND verified_profile<>'{}'::jsonb)));
CREATE TABLE IF NOT EXISTS reference_clients(
 client_id text PRIMARY KEY,name text NOT NULL,token_hash text UNIQUE NOT NULL,
 scopes jsonb NOT NULL DEFAULT '["search","read","refresh"]',active boolean NOT NULL DEFAULT true,
 minute_limit integer NOT NULL DEFAULT 30 CHECK(minute_limit BETWEEN 1 AND 300),
 daily_limit integer NOT NULL DEFAULT 1000 CHECK(daily_limit BETWEEN 1 AND 100000),
 refresh_daily_limit integer NOT NULL DEFAULT 20 CHECK(refresh_daily_limit BETWEEN 0 AND 500),
 expires_at timestamptz,created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS reference_request_budgets(
 client_id text NOT NULL REFERENCES reference_clients(client_id),bucket text NOT NULL,
 used integer NOT NULL DEFAULT 0,updated_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(client_id,bucket));
CREATE TABLE IF NOT EXISTS reference_requests(
 request_id text PRIMARY KEY,client_id text REFERENCES reference_clients(client_id),
 operation text NOT NULL,query text NOT NULL DEFAULT '',parameters jsonb NOT NULL DEFAULT '{}',
 response jsonb NOT NULL DEFAULT '{}',http_status integer NOT NULL DEFAULT 202,error_code text NOT NULL DEFAULT '',
 result_count integer NOT NULL DEFAULT 0,cache_hit boolean NOT NULL DEFAULT false,
 llm_calls integer NOT NULL DEFAULT 0,llm_tokens integer NOT NULL DEFAULT 0,external_calls integer NOT NULL DEFAULT 0,
 elapsed_ms integer,created_at timestamptz NOT NULL DEFAULT now(),completed_at timestamptz);
CREATE INDEX IF NOT EXISTS reference_requests_client_time_idx ON reference_requests(client_id,created_at DESC);
CREATE TABLE IF NOT EXISTS reference_cache(
 cache_key text PRIMARY KEY,corpus_watermark text NOT NULL,response jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),expires_at timestamptz NOT NULL);
CREATE TABLE IF NOT EXISTS reference_evidence(
 evidence_id text PRIMARY KEY,article_id text NOT NULL REFERENCES articles(id),article_version integer NOT NULL,
 research_topic text NOT NULL DEFAULT '',claim_text text NOT NULL,evidence_excerpt text NOT NULL,
 evidence_location jsonb NOT NULL,source_url text NOT NULL,verification_status text NOT NULL,
 content_sha256 text NOT NULL,provenance jsonb NOT NULL DEFAULT '{}',payload jsonb NOT NULL DEFAULT '{}',
 first_request_id text REFERENCES reference_requests(request_id),extracted_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS reference_evidence_article_idx ON reference_evidence(article_id,article_version);
CREATE TABLE IF NOT EXISTS reference_jobs(
 job_id text PRIMARY KEY REFERENCES jobs(id),client_id text NOT NULL REFERENCES reference_clients(client_id),
 request_id text REFERENCES reference_requests(request_id),query text NOT NULL,topics jsonb NOT NULL DEFAULT '[]',
 checkpoint jsonb NOT NULL DEFAULT '{}',created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS reference_content_grants(
 article_id text PRIMARY KEY REFERENCES articles(id),fulltext_export_allowed boolean NOT NULL DEFAULT false,
 rights_basis text NOT NULL,granted_by text NOT NULL,valid_until timestamptz,
 created_at timestamptz NOT NULL DEFAULT now());
