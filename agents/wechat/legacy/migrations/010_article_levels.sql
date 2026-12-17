-- Append quality decisions and acquisition observations without rewriting raw bodies.
CREATE TABLE IF NOT EXISTS article_quality_assessments (
 id text PRIMARY KEY, article_id text NOT NULL REFERENCES articles(id),article_version integer NOT NULL,
 policy_version text NOT NULL,document_hash text NOT NULL,quality_level integer NOT NULL CHECK(quality_level BETWEEN 1 AND 4),
 content_relation text NOT NULL,text_complete boolean NOT NULL,media_complete boolean NOT NULL,
 original_wechat_url text NOT NULL DEFAULT '',permission_state text NOT NULL,
 account_attribution_status text NOT NULL DEFAULT 'PENDING',account_key text NOT NULL DEFAULT '',
 reasons jsonb NOT NULL DEFAULT '[]',evidence jsonb NOT NULL DEFAULT '{}',assessed_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(article_id,article_version,policy_version,document_hash)
);
CREATE TABLE IF NOT EXISTS article_acquisition_observations (
 id text PRIMARY KEY,article_id text REFERENCES articles(id),job_id text,url text NOT NULL,
 idempotency_key text UNIQUE NOT NULL,actual_request_sent boolean,
 http_status integer,response_type text NOT NULL DEFAULT '',failure_kind text NOT NULL DEFAULT '',
 permission_state text NOT NULL DEFAULT 'UNKNOWN',raw_evidence_path text NOT NULL DEFAULT '',
 evidence jsonb NOT NULL DEFAULT '{}',observed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS article_quality_level_idx ON article_quality_assessments(quality_level,article_id,article_version);
CREATE INDEX IF NOT EXISTS article_acquisition_failure_idx ON article_acquisition_observations(failure_kind,observed_at);
