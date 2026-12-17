CREATE TABLE IF NOT EXISTS author_field_observations (
 observation_id text PRIMARY KEY, author_id uuid NOT NULL REFERENCES author_profiles,
 field_name text NOT NULL, field_value jsonb NOT NULL, source_url text NOT NULL,
 source_type text NOT NULL CHECK(source_type IN ('A','B','C','D')),
 collected_at timestamptz NOT NULL, verification_status text NOT NULL,
 quote text NOT NULL, run_id uuid, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS author_field_observations_author ON author_field_observations(author_id,field_name,collected_at DESC);
CREATE TABLE IF NOT EXISTS author_collection_stats (
 author_id uuid PRIMARY KEY REFERENCES author_profiles, published_count int NOT NULL,
 recent_count int NOT NULL, observed_count int NOT NULL, identity_completeness int NOT NULL,
 priority_basis text, source_fingerprint text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS author_collection_jobs (
 job_id uuid PRIMARY KEY, author_id uuid NOT NULL REFERENCES author_profiles,
 state text NOT NULL DEFAULT 'pending', attempts int NOT NULL DEFAULT 0,
 due_at timestamptz NOT NULL DEFAULT now(), lease_until timestamptz,
 checkpoint jsonb NOT NULL DEFAULT '{}', error text, created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS author_collection_one_active ON author_collection_jobs(author_id) WHERE state IN ('pending','running','retry');
CREATE TABLE IF NOT EXISTS author_collection_events (
 event_id bigserial PRIMARY KEY, job_id uuid, author_id uuid,
 event_type text NOT NULL, details jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS author_collection_http_cache (
 url text PRIMARY KEY, document jsonb NOT NULL, collected_at timestamptz NOT NULL DEFAULT now()
);
