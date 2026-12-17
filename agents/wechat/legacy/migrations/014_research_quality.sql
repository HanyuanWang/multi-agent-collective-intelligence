-- Additive evidence-chain quality layer. Original observations/source versions are immutable.
CREATE TABLE IF NOT EXISTS rq_claims(
 research_id text PRIMARY KEY, observation_id text UNIQUE NOT NULL REFERENCES research_observations(id),
 document_id text NOT NULL REFERENCES research_documents(id), article_id text NOT NULL, article_version integer NOT NULL,
 topic_id text, research_type text NOT NULL, claim_text text NOT NULL, original_evidence text NOT NULL,
 evidence_location jsonb NOT NULL, source_url text NOT NULL, extraction_method text NOT NULL,
 claim_kind text NOT NULL, priority text NOT NULL, body_complete boolean NOT NULL,
 eligibility text NOT NULL, verification_status text NOT NULL DEFAULT 'UNVERIFIED', verified_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS rq_claim_topics(research_id text NOT NULL REFERENCES rq_claims(research_id),topic_id text NOT NULL,topic_label text NOT NULL,PRIMARY KEY(research_id,topic_id));
CREATE TABLE IF NOT EXISTS rq_quantities(
 research_id text PRIMARY KEY REFERENCES rq_claims(research_id), metric_type text NOT NULL,
 value text NOT NULL, unit text, currency text, statistical_year integer, geography text,
 research_object text, source_expression text NOT NULL, source_urls jsonb NOT NULL DEFAULT '[]',
 measurement_basis text, is_estimate boolean, verification_status text NOT NULL DEFAULT 'UNVERIFIED',
 fields jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS rq_imports(id text PRIMARY KEY,packet_hash text NOT NULL UNIQUE,source_path text NOT NULL,case_count integer NOT NULL,receipt jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS rq_sources(
 id text PRIMARY KEY,url text NOT NULL,title text NOT NULL DEFAULT '',publisher text NOT NULL DEFAULT '',source_type text NOT NULL,
 fetched_at text,method text NOT NULL,http_status integer,access_status text NOT NULL,tool_reference text,
 raw_path text NOT NULL,raw_sha256 text NOT NULL,text_sha256 text NOT NULL,source_text text NOT NULL,
 UNIQUE(url,raw_sha256,text_sha256),created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS rq_cases(
 id text PRIMARY KEY,research_id text NOT NULL REFERENCES rq_claims(research_id),import_id text NOT NULL REFERENCES rq_imports(id),
 cohort text NOT NULL,outcome text NOT NULL,conclusion text NOT NULL,comparison jsonb NOT NULL,verified_at timestamptz,
 evidence_count integer NOT NULL,packet_case jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),UNIQUE(import_id,research_id,cohort));
CREATE TABLE IF NOT EXISTS rq_external_evidence(
 id text PRIMARY KEY,case_id text NOT NULL REFERENCES rq_cases(id),source_id text NOT NULL REFERENCES rq_sources(id),
 quote text NOT NULL,location text NOT NULL,relation text NOT NULL,independence_group text NOT NULL DEFAULT '',
 reason text NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS rq_field_corrections(
 id text PRIMARY KEY,case_id text NOT NULL REFERENCES rq_cases(id),research_id text NOT NULL REFERENCES rq_claims(research_id),
 field text NOT NULL,original_value jsonb NOT NULL,corrected_value jsonb NOT NULL,reason text NOT NULL,evidence_url text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS rq_claim_doc_idx ON rq_claims(document_id);
CREATE INDEX IF NOT EXISTS rq_claim_status_idx ON rq_claims(verification_status,priority);
CREATE INDEX IF NOT EXISTS rq_claim_topic_idx ON rq_claim_topics(topic_id,research_id);
CREATE INDEX IF NOT EXISTS rq_case_claim_idx ON rq_cases(research_id,created_at DESC);
CREATE INDEX IF NOT EXISTS rq_quant_type_idx ON rq_quantities(metric_type,verification_status);
