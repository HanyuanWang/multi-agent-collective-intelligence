-- Independent transport states and logical-request budgets. Legacy counters remain untouched.
CREATE TABLE IF NOT EXISTS collection_channels (
 channel_id text PRIMARY KEY,display_name text NOT NULL,state text NOT NULL DEFAULT 'UNKNOWN'
 CHECK(state IN ('READY','UNKNOWN','AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED','UNCONFIGURED','DEGRADED')),
 authorization_kind text NOT NULL,quota_origin text NOT NULL,daily_limit integer,
 reason text NOT NULL DEFAULT '',next_allowed_condition text NOT NULL DEFAULT '',retry_at timestamptz,
 evidence jsonb NOT NULL DEFAULT '{}',probe_lease_until timestamptz,updated_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE collection_channels ADD COLUMN IF NOT EXISTS probe_lease_until timestamptz;
CREATE TABLE IF NOT EXISTS channel_host_holds (
 channel_id text NOT NULL REFERENCES collection_channels(channel_id),host text NOT NULL,
 state text NOT NULL,reason text NOT NULL DEFAULT '',retry_at timestamptz,
 next_allowed_condition text NOT NULL DEFAULT '',evidence jsonb NOT NULL DEFAULT '{}',
 probe_lease_until timestamptz,updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(channel_id,host)
);
CREATE TABLE IF NOT EXISTS channel_budget_counters (
 channel_id text NOT NULL REFERENCES collection_channels(channel_id),day_bj date NOT NULL,
 used integer NOT NULL DEFAULT 0 CHECK(used>=0),daily_limit integer,
 carryover_used integer NOT NULL DEFAULT 0,metadata jsonb NOT NULL DEFAULT '{}',
 updated_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(channel_id,day_bj)
);
CREATE TABLE IF NOT EXISTS channel_host_budget_counters (
 channel_id text NOT NULL REFERENCES collection_channels(channel_id),host text NOT NULL,day_bj date NOT NULL,
 used integer NOT NULL DEFAULT 0,daily_limit integer NOT NULL,updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(channel_id,host,day_bj)
);
CREATE TABLE IF NOT EXISTS channel_budget_imports (
 legacy_key text PRIMARY KEY,day_bj date NOT NULL,legacy_used integer NOT NULL,
 allocations jsonb NOT NULL,method text NOT NULL,evidence jsonb NOT NULL,
 imported_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS channel_events (
 id bigserial PRIMARY KEY,channel_id text NOT NULL,host text NOT NULL DEFAULT '',
 state text NOT NULL,reason text NOT NULL,evidence jsonb NOT NULL,
 retry_at timestamptz,created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS channel_authorization_probes (
 channel_id text NOT NULL REFERENCES collection_channels(channel_id),revision_hash text NOT NULL,
 attempted_at timestamptz NOT NULL DEFAULT now(),outcome text NOT NULL DEFAULT 'UNKNOWN',
 PRIMARY KEY(channel_id,revision_hash)
);
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS channel_id text NOT NULL DEFAULT '';
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS channel_scope text NOT NULL DEFAULT '';
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS blocked_state text NOT NULL DEFAULT '';
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS blocked_condition text NOT NULL DEFAULT '';
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS resume_after timestamptz;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS network_attempts integer NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS jobs_channel_resume_idx ON jobs(channel_id,blocked_state,resume_after);
CREATE INDEX IF NOT EXISTS channel_events_state_idx ON channel_events(channel_id,created_at);
