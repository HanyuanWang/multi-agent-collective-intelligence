-- Additive preliminary reading only: never advances artifact/deep-analysis state.
CREATE TABLE preanalysis_batches (
 id text PRIMARY KEY, identity_key text UNIQUE NOT NULL, analyzer_version text NOT NULL,
 scope jsonb NOT NULL, manifest jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE preanalysis_batch_items (
 id text PRIMARY KEY, batch_id text NOT NULL REFERENCES preanalysis_batches(id),
 candidate_id text NOT NULL REFERENCES research_candidates(id),
 metadata_version_id text REFERENCES candidate_versions(id),
 eligibility jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(batch_id,candidate_id)
);
CREATE TABLE preanalysis_records (
 id text PRIMARY KEY, candidate_id text NOT NULL REFERENCES research_candidates(id),
 metadata_version_id text REFERENCES candidate_versions(id),
 artifact_version_id text REFERENCES artifact_versions(id),
 analyzer_version text NOT NULL, source_fingerprint text NOT NULL,
 source_snapshot jsonb NOT NULL, analysis jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(candidate_id,source_fingerprint,analyzer_version),
 CHECK(analysis->>'deep_analysis_complete'='false'),
 CHECK(analysis->>'external_model_calls'='0')
);
CREATE TABLE preanalysis_task_state (
 item_id text PRIMARY KEY REFERENCES preanalysis_batch_items(id),
 state text NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','running','retry_wait','completed','source_missing','failed')),
 attempts integer NOT NULL DEFAULT 0, claimed_by text, heartbeat timestamptz,
 next_run_at timestamptz NOT NULL DEFAULT now(), record_id text REFERENCES preanalysis_records(id),
 error jsonb, updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE preanalysis_events (
 id bigserial PRIMARY KEY, batch_id text NOT NULL REFERENCES preanalysis_batches(id),
 item_id text REFERENCES preanalysis_batch_items(id), event_type text NOT NULL,
 details jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX preanalysis_task_queue ON preanalysis_task_state(state,next_run_at);
CREATE INDEX preanalysis_batch_lookup ON preanalysis_batch_items(batch_id,candidate_id);
CREATE INDEX preanalysis_candidate_records ON preanalysis_records(candidate_id,created_at DESC);
CREATE INDEX preanalysis_batch_events ON preanalysis_events(batch_id,id);
CREATE FUNCTION preanalysis_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'Preliminary analysis evidence and checkpoints are append-only'; END $$;
CREATE TRIGGER preanalysis_batches_immutable BEFORE UPDATE OR DELETE ON preanalysis_batches
 FOR EACH ROW EXECUTE FUNCTION preanalysis_append_only();
CREATE TRIGGER preanalysis_items_immutable BEFORE UPDATE OR DELETE ON preanalysis_batch_items
 FOR EACH ROW EXECUTE FUNCTION preanalysis_append_only();
CREATE TRIGGER preanalysis_records_immutable BEFORE UPDATE OR DELETE ON preanalysis_records
 FOR EACH ROW EXECUTE FUNCTION preanalysis_append_only();
CREATE TRIGGER preanalysis_events_immutable BEFORE UPDATE OR DELETE ON preanalysis_events
 FOR EACH ROW EXECUTE FUNCTION preanalysis_append_only();
