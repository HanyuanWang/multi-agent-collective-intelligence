-- Preserve unknown-dimension evidence independently of numeric scores.
-- Numeric score upserts must never be blocked by an unknown placeholder.
CREATE TABLE IF NOT EXISTS author_dimension_gap_reviews (
 author_id uuid NOT NULL REFERENCES author_profiles(author_id),
 metric_name text NOT NULL,
 document jsonb NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(author_id, metric_name),
 CHECK(document->>'score' IS NULL)
);
