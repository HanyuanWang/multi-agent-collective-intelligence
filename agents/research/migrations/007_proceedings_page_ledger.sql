CREATE TABLE proceedings_pages (
 id text PRIMARY KEY,
 harvest_id text NOT NULL REFERENCES proceedings_harvests(id),
 request_cursor jsonb NOT NULL, next_cursor jsonb NOT NULL,
 candidates integer NOT NULL, unmatched integer NOT NULL, unparsed integer NOT NULL,
 coverage jsonb NOT NULL, received_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX proceedings_pages_harvest_idx ON proceedings_pages(harvest_id);
