-- Unicode token projection on the existing database; not a second content store.
CREATE TABLE IF NOT EXISTS reference_term_index(
 document_id text PRIMARY KEY REFERENCES research_documents(id),source_hash text NOT NULL,
 search_text_sha256 text NOT NULL,terms text[] NOT NULL,projection_version text NOT NULL,
 indexed_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS reference_term_index_terms_idx ON reference_term_index USING gin(terms);
CREATE TABLE IF NOT EXISTS reference_index_runs(
 run_id text PRIMARY KEY,status text NOT NULL,checkpoint text NOT NULL DEFAULT '',
 processed integer NOT NULL DEFAULT 0,error text NOT NULL DEFAULT '',
 started_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now());
