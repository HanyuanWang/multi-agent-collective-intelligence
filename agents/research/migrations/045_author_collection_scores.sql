CREATE TABLE IF NOT EXISTS author_collection_scores (
 author_id uuid REFERENCES author_profiles, metric_name text NOT NULL,
 document jsonb NOT NULL, updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(author_id,metric_name)
);
