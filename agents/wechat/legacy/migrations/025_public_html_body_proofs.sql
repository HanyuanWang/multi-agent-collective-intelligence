-- Versioned complete selected HTML body evidence, from an actual retained READ.
-- No network/quota or original receipt/article updates occur in this migration.
CREATE TABLE IF NOT EXISTS qv_html_body_proofs (
 proof_id text PRIMARY KEY,
 parent_receipt_id text NOT NULL REFERENCES qv_http_receipts(receipt_id),
 parser_version text NOT NULL CHECK(parser_version='quantitative-public-html-body-parser-1.0'),
 capture_mode text NOT NULL CHECK(capture_mode='DERIVED_PUBLIC_HTML_BODY'),
 source_url text NOT NULL,
 parent_capture_mode text NOT NULL CHECK(parent_capture_mode IN ('NEW_HTTP','IMMUTABLE_PUBLIC_ARCHIVE')),
 parent_observed_at timestamptz NOT NULL,
 parent_body_sha256 text NOT NULL CHECK(parent_body_sha256 ~ '^[a-f0-9]{64}$'),
 parent_envelope_sha256 text NOT NULL CHECK(parent_envelope_sha256 ~ '^[a-f0-9]{64}$'),
 body_dom_path text NOT NULL CHECK(length(body_dom_path)>1),
 selected_body_html_sha256 text NOT NULL CHECK(selected_body_html_sha256 ~ '^[a-f0-9]{64}$'),
 segment_count integer NOT NULL CHECK(segment_count>0),
 body_text_sha256 text NOT NULL CHECK(body_text_sha256 ~ '^[a-f0-9]{64}$'),
 envelope_path text NOT NULL,
 envelope_sha256 text NOT NULL CHECK(envelope_sha256 ~ '^[a-f0-9]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(parent_receipt_id,parser_version),
 UNIQUE(envelope_path,envelope_sha256));
CREATE INDEX IF NOT EXISTS qv_html_body_parent_idx ON qv_html_body_proofs(parent_receipt_id);