-- Compact publication ordering projection. Populate only with source-validated dates.
CREATE TABLE IF NOT EXISTS weekly_scholar_publications (
 paper_id text PRIMARY KEY REFERENCES research_candidates(id),
 source_version_id text REFERENCES candidate_versions(id),
 formal_publication_date date NOT NULL,
 date_precision text NOT NULL CHECK(date_precision='day'),
 date_basis text NOT NULL,
 source_url text NOT NULL,
 source_fingerprint text NOT NULL,
 author_names jsonb NOT NULL DEFAULT '[]',
 metadata jsonb NOT NULL DEFAULT '{}',
 indexed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS weekly_scholar_publication_order ON weekly_scholar_publications(formal_publication_date DESC,paper_id);
CREATE TABLE IF NOT EXISTS weekly_scholar_index_checkpoints (
 scope text PRIMARY KEY,cursor jsonb NOT NULL DEFAULT '{}',
 examined bigint NOT NULL DEFAULT 0,accepted bigint NOT NULL DEFAULT 0,
 state text NOT NULL DEFAULT 'pending',updated_at timestamptz NOT NULL DEFAULT now()
);
