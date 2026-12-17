-- Public article discovery never requires a confirmed account identity.
CREATE TABLE IF NOT EXISTS article_search_campaigns (
 id text PRIMARY KEY,window_start timestamptz NOT NULL,window_end timestamptz NOT NULL,
 status text NOT NULL DEFAULT 'ACTIVE',parameters jsonb NOT NULL DEFAULT '{}',
 created_at timestamptz NOT NULL DEFAULT now(),CHECK(window_start<window_end)
);
CREATE TABLE IF NOT EXISTS article_search_shards (
 id text PRIMARY KEY,campaign_id text NOT NULL REFERENCES article_search_campaigns(id),
 shard_key text UNIQUE NOT NULL,path text NOT NULL,source_subject text NOT NULL,
 account_id text REFERENCES scope_members(id),window_start timestamptz NOT NULL,window_end timestamptz NOT NULL,
 query text NOT NULL,provider text NOT NULL,cursor jsonb NOT NULL DEFAULT '{}',
 status text NOT NULL DEFAULT 'QUEUED',actual_search_count integer NOT NULL DEFAULT 0,
 saved_count integer NOT NULL DEFAULT 0,last_error text NOT NULL DEFAULT '',
 last_searched_at timestamptz,created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS article_search_observations (
 id text PRIMARY KEY,shard_id text NOT NULL REFERENCES article_search_shards(id),job_id text,
 query text NOT NULL,provider text NOT NULL,http_status integer,response_type text,
 status text NOT NULL,results jsonb NOT NULL,raw_evidence_path text NOT NULL DEFAULT '',
 evidence_hash text NOT NULL,proof jsonb NOT NULL DEFAULT '{}',
 observed_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS article_leads (
 id text PRIMARY KEY,canonical_url text UNIQUE NOT NULL,url text NOT NULL,title text NOT NULL DEFAULT '',
 snippet text NOT NULL DEFAULT '',published_at timestamptz,account_name_hint text NOT NULL DEFAULT '',
 account_id text REFERENCES scope_members(id),attribution_status text NOT NULL DEFAULT 'PENDING',
 source_kind text NOT NULL,original_wechat_url text NOT NULL DEFAULT '',article_id text REFERENCES articles(id),
 first_observation_id text NOT NULL REFERENCES article_search_observations(id),
 last_observation_id text NOT NULL REFERENCES article_search_observations(id),
 metadata jsonb NOT NULL DEFAULT '{}',first_discovered_at timestamptz NOT NULL DEFAULT now(),
 last_seen_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS article_lead_observations (
 lead_id text NOT NULL REFERENCES article_leads(id),observation_id text NOT NULL REFERENCES article_search_observations(id),
 account_id text REFERENCES scope_members(id),source_subject text NOT NULL DEFAULT '',
 PRIMARY KEY(lead_id,observation_id)
);
CREATE INDEX IF NOT EXISTS article_shard_state_idx ON article_search_shards(campaign_id,status);
CREATE INDEX IF NOT EXISTS article_lead_article_idx ON article_leads(article_id);
