CREATE TABLE IF NOT EXISTS research_article_versions (
 note_id text NOT NULL REFERENCES raw_notes,body_hash text NOT NULL,
 snapshot jsonb NOT NULL,saved_at timestamptz NOT NULL DEFAULT now(),
 reason text NOT NULL DEFAULT 'body_revision_requires_reclassification',
 PRIMARY KEY(note_id,body_hash)
);
