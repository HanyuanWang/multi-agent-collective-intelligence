-- Failed HTTP links are transport observations, never successful source bodies.
CREATE TABLE source_history_failures (
 id text PRIMARY KEY,inventory_id text NOT NULL REFERENCES source_history_inventories(id),
 generation integer NOT NULL,task_id text NOT NULL REFERENCES pipeline_queue(id),
 source_id text NOT NULL REFERENCES source_registry(id),page_key text NOT NULL,
 original_requested_url text NOT NULL,source_url text NOT NULL,error jsonb NOT NULL,
 request_cursor jsonb NOT NULL,next_cursor jsonb NOT NULL,prior_queue_snapshot jsonb NOT NULL,
 evidence jsonb NOT NULL,checked_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(inventory_id,generation,page_key),CHECK(error->>'code' IN ('http_404','http_410'))
);
CREATE INDEX source_history_failures_inventory ON source_history_failures(inventory_id,generation,checked_at);
CREATE FUNCTION retain_source_history_failure() RETURNS trigger LANGUAGE plpgsql AS $$
 BEGIN RAISE EXCEPTION 'Source-history transport failure evidence is append-only'; END;
$$;
CREATE TRIGGER retain_source_history_failure BEFORE UPDATE OR DELETE ON source_history_failures
 FOR EACH ROW EXECUTE FUNCTION retain_source_history_failure();
