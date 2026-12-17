-- Public provider/archive observations are not fabricated search executions.
-- Existing search observations and their foreign keys remain untouched.
ALTER TABLE article_leads ALTER COLUMN first_observation_id DROP NOT NULL;
ALTER TABLE article_leads ALTER COLUMN last_observation_id DROP NOT NULL;
CREATE TABLE IF NOT EXISTS article_provider_observations (
 id text PRIMARY KEY,
 lead_id text NOT NULL REFERENCES article_leads(id),
 provider text NOT NULL,
 batch_id text NOT NULL REFERENCES directory_batches(id),
 evidence_hash text NOT NULL UNIQUE,
 identity_status text NOT NULL DEFAULT 'UNVERIFIED',
 identity_reason text NOT NULL DEFAULT '',
 metadata jsonb NOT NULL DEFAULT '{}',
 observed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS article_provider_lead_idx ON article_provider_observations(lead_id);
CREATE INDEX IF NOT EXISTS article_provider_batch_idx ON article_provider_observations(batch_id);

CREATE OR REPLACE FUNCTION article_provider_observations_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'provider observations are append-only; append a new observation instead';
END;
$$;
CREATE TRIGGER article_provider_observations_immutable BEFORE UPDATE OR DELETE ON article_provider_observations
 FOR EACH ROW EXECUTE FUNCTION article_provider_observations_append_only();
CREATE TRIGGER article_provider_observations_no_truncate BEFORE TRUNCATE ON article_provider_observations
 FOR EACH STATEMENT EXECUTE FUNCTION article_provider_observations_append_only();
