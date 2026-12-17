-- Derived table evidence from an existing actual public READ; zero new HTTP.
CREATE TABLE IF NOT EXISTS qv_html_table_proofs (
 proof_id text PRIMARY KEY,
 parent_receipt_id text NOT NULL REFERENCES qv_http_receipts(receipt_id),
 parser_version text NOT NULL CHECK(parser_version='quantitative-html-table-parser-1.0'),
 capture_mode text NOT NULL CHECK(capture_mode='DERIVED_HTML_TABLES'),
 source_url text NOT NULL,
 parent_capture_mode text NOT NULL CHECK(parent_capture_mode IN ('NEW_HTTP','IMMUTABLE_PUBLIC_ARCHIVE')),
 parent_observed_at timestamptz NOT NULL,
 parent_body_sha256 text NOT NULL,
 parent_envelope_sha256 text NOT NULL,
 table_count integer NOT NULL CHECK(table_count>0),
 table_text_sha256 text NOT NULL,
 envelope_path text NOT NULL,
 envelope_sha256 text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(parent_receipt_id,parser_version),
 UNIQUE(envelope_path,envelope_sha256));
CREATE INDEX IF NOT EXISTS qv_html_table_parent_idx ON qv_html_table_proofs(parent_receipt_id);
