ALTER TABLE paper_index_state ADD COLUMN publication_date date;
ALTER TABLE paper_index_state ADD COLUMN index_date date;
ALTER TABLE paper_index_state ADD COLUMN date_basis text;
ALTER TABLE paper_index_state ADD COLUMN date_precision text;
ALTER TABLE paper_index_state ADD COLUMN last_source_check_at timestamptz;
ALTER TABLE paper_index_state ADD COLUMN normalized_at timestamptz NOT NULL DEFAULT now();
CREATE TABLE proceedings_harvests (
 id text PRIMARY KEY REFERENCES pipeline_queue(id), provider text NOT NULL, scope jsonb NOT NULL,
 pages integer NOT NULL DEFAULT 0, records_seen integer NOT NULL DEFAULT 0,
 coverage jsonb NOT NULL DEFAULT '{}',source_total integer,state text NOT NULL DEFAULT 'queued',
 last_synced_at timestamptz,created_at timestamptz NOT NULL DEFAULT now()
);
