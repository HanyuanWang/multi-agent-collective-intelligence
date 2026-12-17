-- Complete local PDF re-reading; preserve original failed/successful HTTP receipts.
CREATE TABLE IF NOT EXISTS qv_pdf_proofs (
 proof_id text PRIMARY KEY,parent_receipt_id text NOT NULL REFERENCES qv_http_receipts(receipt_id),
 parser_version text NOT NULL CHECK(parser_version='quantitative-public-pdf-parser-1.0'),
 capture_mode text NOT NULL CHECK(capture_mode='DERIVED_PUBLIC_PDF'),source_url text NOT NULL,
 parent_state text NOT NULL CHECK(parent_state IN ('READ','READ_FAILED')),
 parent_capture_mode text NOT NULL CHECK(parent_capture_mode IN ('NEW_HTTP','IMMUTABLE_PUBLIC_ARCHIVE')),
 parent_observed_at timestamptz NOT NULL,parent_body_sha256 text NOT NULL,parent_provenance_sha256 text NOT NULL,
 page_count integer NOT NULL CHECK(page_count BETWEEN 1 AND 500),full_text_sha256 text NOT NULL,
 envelope_path text NOT NULL,envelope_sha256 text NOT NULL,created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(parent_receipt_id,parser_version),UNIQUE(envelope_path,envelope_sha256));
CREATE INDEX IF NOT EXISTS qv_pdf_parent_idx ON qv_pdf_proofs(parent_receipt_id);
