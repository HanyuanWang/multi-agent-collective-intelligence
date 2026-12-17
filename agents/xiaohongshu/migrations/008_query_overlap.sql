BEGIN;
SET LOCAL search_path=xhs_venture;
CREATE TABLE IF NOT EXISTS query_result_fingerprints(job_id uuid PRIMARY KEY REFERENCES collection_jobs,target text NOT NULL,fingerprint text NOT NULL,unique_notes int NOT NULL,nearest_job uuid,nearest_jaccard numeric,computed_at timestamptz NOT NULL DEFAULT now());
INSERT INTO schema_migrations(name) VALUES('008_query_overlap') ON CONFLICT DO NOTHING;
COMMIT;
