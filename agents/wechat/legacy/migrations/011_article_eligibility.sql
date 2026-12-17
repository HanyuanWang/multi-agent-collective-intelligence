-- Non-article research materials remain in raw storage, with versioned exclusion evidence.
CREATE TABLE IF NOT EXISTS article_eligibility_reviews (
 id text PRIMARY KEY,article_id text NOT NULL REFERENCES articles(id),article_version integer NOT NULL,
 document_hash text NOT NULL,article_eligible boolean,kind text NOT NULL DEFAULT 'UNKNOWN',
 reason text NOT NULL,evidence_quotes jsonb NOT NULL DEFAULT '[]',reviewer_version text NOT NULL,
 review_hash text NOT NULL,reviewed_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(article_id,article_version,document_hash,reviewer_version,review_hash)
);
CREATE INDEX IF NOT EXISTS article_eligibility_current_idx ON article_eligibility_reviews(article_id,article_version,document_hash,reviewed_at);
