
CREATE TABLE IF NOT EXISTS alphapai_calls (
 id text PRIMARY KEY, job_id text, tool text NOT NULL, arguments jsonb NOT NULL,
 status text NOT NULL DEFAULT 'STARTED', response_metadata jsonb NOT NULL DEFAULT '{}',
 cost numeric, error text NOT NULL DEFAULT '', started_at timestamptz NOT NULL DEFAULT now(),
 finished_at timestamptz
);
CREATE TABLE IF NOT EXISTS alphapai_article_links (
 id text PRIMARY KEY, article_id text NOT NULL REFERENCES articles(id),
 whitelist_id text NOT NULL REFERENCES alpha_whitelist_accounts(whitelist_id),
 account_name text NOT NULL, account_identifier text NOT NULL,
 title text NOT NULL, published_at text NOT NULL, original_url text NOT NULL,
 canonical_url text NOT NULL UNIQUE, provider_article_id text NOT NULL,
 source_provider text NOT NULL DEFAULT 'ALPHAPAI', collection_job_id text NOT NULL REFERENCES jobs(id),
 discovered_at timestamptz NOT NULL DEFAULT now(), fetch_job_id text REFERENCES jobs(id),
 UNIQUE(whitelist_id,provider_article_id)
);
CREATE TABLE IF NOT EXISTS alphapai_history_windows (
 whitelist_id text NOT NULL REFERENCES alpha_whitelist_accounts(whitelist_id),
 start_date text NOT NULL, end_date text NOT NULL, next_page integer NOT NULL DEFAULT 1,
 pages_done integer NOT NULL DEFAULT 0, returned_count integer NOT NULL DEFAULT 0,
 total_reported integer, provider_pages integer, state text NOT NULL DEFAULT 'PENDING',
 stop_reason text NOT NULL DEFAULT '', updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(whitelist_id,start_date,end_date)
);
CREATE INDEX IF NOT EXISTS alphapai_calls_time ON alphapai_calls(started_at);
