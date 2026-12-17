ALTER TABLE corpus_review_jobs ADD COLUMN IF NOT EXISTS search_failures int NOT NULL DEFAULT 0;
ALTER TABLE corpus_review_jobs ADD COLUMN IF NOT EXISTS review_failures int NOT NULL DEFAULT 0;
