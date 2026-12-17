ALTER TABLE jobs ADD COLUMN IF NOT EXISTS business_state text NOT NULL DEFAULT 'RUNNING'
 CHECK(business_state IN ('COMPLETED','PARTIAL','BLOCKED','PAUSED_BUDGET','FAILED','RUNNING'));
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS paused boolean NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS monitor_runs (
 id text PRIMARY KEY,scope_version text NOT NULL,scope_member_id text NOT NULL,
 run_kind text NOT NULL,period_key text NOT NULL,day_bj date NOT NULL,
 started_at timestamptz NOT NULL DEFAULT now(),ended_at timestamptz,
 business_state text NOT NULL DEFAULT 'RUNNING',discovered_count integer NOT NULL DEFAULT 0,
 details jsonb NOT NULL DEFAULT '{}',UNIQUE(scope_member_id,run_kind,period_key)
);
CREATE TABLE IF NOT EXISTS runtime_state (
 key text PRIMARY KEY,value jsonb NOT NULL,updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS article_processing (
 article_id text NOT NULL REFERENCES articles(id),article_version integer NOT NULL,
 scope_version text NOT NULL,temporal_class text NOT NULL,
 relevance text NOT NULL DEFAULT 'PENDING',relevance_reason text NOT NULL,
 execution_status text NOT NULL,template_status text NOT NULL,
 field_states jsonb NOT NULL DEFAULT '{}',analysis_scope text NOT NULL,
 evidence_checked integer NOT NULL DEFAULT 0,evidence_invalid integer NOT NULL DEFAULT 0,
 updated_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(article_id,article_version,scope_version)
);
CREATE TABLE IF NOT EXISTS quality_batches (
 id text PRIMARY KEY,scope_version text NOT NULL,seed text NOT NULL,
 method text NOT NULL,eligible_count integer NOT NULL,sample_ids jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),status text NOT NULL DEFAULT 'PENDING_INDEPENDENT_REVIEW'
);
CREATE TABLE IF NOT EXISTS quality_reviews (
 id text PRIMARY KEY,batch_id text NOT NULL REFERENCES quality_batches(id),directory_id text NOT NULL,
 reviewer text NOT NULL,independent boolean NOT NULL DEFAULT true,
 checked_facts integer NOT NULL DEFAULT 0,supported_correct integer NOT NULL DEFAULT 0,
 annotated_target_facts integer NOT NULL DEFAULT 0,correctly_extracted integer NOT NULL DEFAULT 0,
 gold_relevance text NOT NULL,severe_errors jsonb NOT NULL DEFAULT '[]',notes text NOT NULL DEFAULT '',
 created_at timestamptz NOT NULL DEFAULT now(),UNIQUE(batch_id,directory_id,reviewer),
 CHECK(supported_correct<=checked_facts),CHECK(correctly_extracted<=annotated_target_facts)
);
CREATE TABLE IF NOT EXISTS source_relationships (
 id text PRIMARY KEY,wechat_directory_id text NOT NULL REFERENCES directory_articles(id),
 alternate_article_id text NOT NULL REFERENCES articles(id),relationship text NOT NULL,
 evidence jsonb NOT NULL,verified_by text NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(wechat_directory_id,alternate_article_id)
);
CREATE INDEX IF NOT EXISTS monitor_member_day_idx ON monitor_runs(scope_member_id,day_bj);
