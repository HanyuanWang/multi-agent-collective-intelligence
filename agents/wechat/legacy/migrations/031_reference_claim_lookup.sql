CREATE INDEX IF NOT EXISTS rq_claims_article_version_created_ref_idx
ON rq_claims(article_id, article_version, created_at DESC);
