-- A source query/frontier inventory is distinct from a complete person's/org's work.
CREATE TABLE source_history_inventories (
 id text PRIMARY KEY,identity_key text UNIQUE NOT NULL,source_id text NOT NULL REFERENCES source_registry(id),
 task_id text NOT NULL UNIQUE REFERENCES pipeline_queue(id),provider text NOT NULL,target_start date NOT NULL,target_end date NOT NULL,
 scope jsonb NOT NULL,state text NOT NULL DEFAULT 'queued',generation integer NOT NULL DEFAULT 1,source_total bigint,source_ids jsonb NOT NULL DEFAULT '[]',
 pagination_complete boolean NOT NULL DEFAULT false,parse_failures integer NOT NULL DEFAULT 0,
 source_evidence jsonb NOT NULL DEFAULT '[]',identity_verified boolean NOT NULL DEFAULT false,
 updated_at timestamptz NOT NULL DEFAULT now(),completed_at timestamptz,CHECK(target_start<=target_end)
);
CREATE INDEX source_history_source ON source_history_inventories(source_id,target_start,target_end);
CREATE TABLE source_history_pages (
 id text PRIMARY KEY,inventory_id text NOT NULL REFERENCES source_history_inventories(id),generation integer NOT NULL DEFAULT 1,page_key text NOT NULL,
 request_cursor jsonb NOT NULL,next_cursor jsonb NOT NULL,source_ids jsonb NOT NULL,source_total bigint,
 raw_sha256 text NOT NULL,raw_path text NOT NULL,source_url text NOT NULL,coverage jsonb NOT NULL,
 exhausted boolean NOT NULL,parse_failures jsonb NOT NULL DEFAULT '[]',checked_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(inventory_id,generation,page_key)
);
CREATE INDEX source_history_pages_scope ON source_history_pages(inventory_id,checked_at);
