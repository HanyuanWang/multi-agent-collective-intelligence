CREATE TABLE IF NOT EXISTS sources (
 id text PRIMARY KEY, registry_key text UNIQUE NOT NULL, name text NOT NULL, kind text NOT NULL,
 url text NOT NULL DEFAULT '', account_name text NOT NULL DEFAULT '', identity_status text NOT NULL DEFAULT 'unverified',
 identity_evidence jsonb NOT NULL DEFAULT '{}', capabilities jsonb NOT NULL DEFAULT '{}',
 original_fields jsonb NOT NULL DEFAULT '{}', enabled boolean NOT NULL DEFAULT false,
 store_content boolean NOT NULL DEFAULT true, interval_minutes integer NOT NULL DEFAULT 360 CHECK(interval_minutes>=5),
 next_run_at timestamptz NOT NULL DEFAULT now(), last_success_at timestamptz, last_checked_at timestamptz,
 last_error text NOT NULL DEFAULT '', created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS articles (
 id text PRIMARY KEY,identity_key text UNIQUE NOT NULL,url text NOT NULL,title text NOT NULL,
 source_kind text NOT NULL,publisher text NOT NULL DEFAULT '',published_at text,
 integrity_status text NOT NULL,analysis_allowed boolean NOT NULL DEFAULT false,
 content_hash text NOT NULL,document jsonb NOT NULL,version integer NOT NULL DEFAULT 1,
 collected_at timestamptz NOT NULL DEFAULT now(),last_checked_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS article_versions (
 id text PRIMARY KEY, article_id text NOT NULL,version integer NOT NULL,document jsonb NOT NULL,
 content_hash text NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),UNIQUE(article_id,version)
);
CREATE TABLE IF NOT EXISTS companies (
 id text PRIMARY KEY,name text UNIQUE NOT NULL,data jsonb NOT NULL DEFAULT '{}',created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS facts (
 id text PRIMARY KEY,article_id text NOT NULL REFERENCES articles(id),article_version integer NOT NULL,
 track text NOT NULL CHECK(track IN ('startup','industry')),category text NOT NULL,entity_name text NOT NULL DEFAULT '',
 field text NOT NULL,value jsonb NOT NULL,quote text NOT NULL,paragraph_id text NOT NULL,
 fact_type text NOT NULL,speaker text,verification_status text NOT NULL,fingerprint text NOT NULL,
 evidence_group text NOT NULL,document jsonb NOT NULL,extracted_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(article_id,article_version,fingerprint)
);
CREATE TABLE IF NOT EXISTS jobs (
 id text PRIMARY KEY,kind text NOT NULL,payload jsonb NOT NULL,dedupe_key text UNIQUE NOT NULL,
 source_id text REFERENCES sources(id),status text NOT NULL DEFAULT 'queued',attempts integer NOT NULL DEFAULT 0,
 max_attempts integer NOT NULL DEFAULT 3,available_at timestamptz NOT NULL DEFAULT now(),
 lease_until timestamptz,worker_token text, error text NOT NULL DEFAULT '',result jsonb NOT NULL DEFAULT '{}',
 created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS logs (
 id bigserial PRIMARY KEY,level text NOT NULL,job_id text,message text NOT NULL,details jsonb NOT NULL DEFAULT '{}',
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS jobs_pending_idx ON jobs(status,available_at);
CREATE INDEX IF NOT EXISTS facts_article_idx ON facts(article_id);
CREATE INDEX IF NOT EXISTS facts_track_idx ON facts(track,category);
ALTER TABLE articles ADD COLUMN IF NOT EXISTS duplicate_of text REFERENCES articles(id);
ALTER TABLE facts ADD COLUMN IF NOT EXISTS active boolean NOT NULL DEFAULT true;
CREATE TABLE IF NOT EXISTS extraction_runs (
 id text PRIMARY KEY,article_id text NOT NULL,article_version integer NOT NULL,
 result jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS article_aliases (
 url text PRIMARY KEY,article_id text NOT NULL REFERENCES articles(id),created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS funding_events (
 id text PRIMARY KEY,event_key text UNIQUE NOT NULL,company_name text NOT NULL,round text,amount_original text,
 currency text,data jsonb NOT NULL,evidence_group text NOT NULL,verification_status text NOT NULL DEFAULT 'source_reported',
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS people (
 id text PRIMARY KEY,company_name text NOT NULL,name text NOT NULL,role text NOT NULL,
 identity_status text NOT NULL DEFAULT 'candidate',evidence_group text NOT NULL,
 UNIQUE(company_name,name,role,evidence_group)
);
DO $corpus$
BEGIN
 IF to_regclass('corpus_record_state') IS NULL THEN
  EXECUTE 'CREATE OR REPLACE VIEW industry_records AS SELECT * FROM facts WHERE track=''industry''';
  EXECUTE 'CREATE OR REPLACE VIEW startup_facts AS SELECT * FROM facts WHERE track=''startup''';
 ELSE
  EXECUTE 'CREATE OR REPLACE VIEW industry_records AS SELECT * FROM facts f WHERE track=''industry'' AND NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type=''LEGACY_FACT'' AND s.record_id=f.id AND s.quality_status IN (''REMOVED'',''QUARANTINED''))';
  EXECUTE 'CREATE OR REPLACE VIEW startup_facts AS SELECT * FROM facts f WHERE track=''startup'' AND NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type=''LEGACY_FACT'' AND s.record_id=f.id AND s.quality_status IN (''REMOVED'',''QUARANTINED''))';
 END IF;
END
$corpus$;
