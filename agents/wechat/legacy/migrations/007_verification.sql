-- Raw company/fact/funding tables remain unchanged; trusted data is additive.
CREATE TABLE IF NOT EXISTS quality_runs (
 id text PRIMARY KEY,status text NOT NULL DEFAULT 'RUNNING',agent_version text NOT NULL,
 scope_version text,window_start timestamptz NOT NULL,window_end timestamptz NOT NULL,
 counts jsonb NOT NULL DEFAULT '{}',parameters jsonb NOT NULL DEFAULT '{}',
 started_at timestamptz NOT NULL DEFAULT now(),finished_at timestamptz
);
CREATE TABLE IF NOT EXISTS verified_entities (
 id text PRIMARY KEY,canonical_key text UNIQUE NOT NULL,canonical_name text NOT NULL,
 chinese_name text,english_name text,entity_type text NOT NULL,website text NOT NULL,
 aliases jsonb NOT NULL DEFAULT '[]',trusted_fields jsonb NOT NULL DEFAULT '{}',
 evidence_ids jsonb NOT NULL DEFAULT '[]',confidence numeric NOT NULL DEFAULT 0,
 review_status text NOT NULL DEFAULT 'AGENT_VERIFIED',last_verified_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS entity_assessments (
 id text PRIMARY KEY,run_id text NOT NULL REFERENCES quality_runs(id),raw_company_id text NOT NULL,
 raw_name text NOT NULL,normalized_name text NOT NULL DEFAULT '',entity_type text NOT NULL DEFAULT 'Other',
 status text NOT NULL DEFAULT 'PENDING',identity_status text NOT NULL DEFAULT 'UNVERIFIED',
 ai_relevance text NOT NULL DEFAULT 'UNKNOWN',confidence numeric NOT NULL DEFAULT 0,
 website text,verified_entity_id text REFERENCES verified_entities(id),assessment jsonb NOT NULL DEFAULT '{}',
 evidence_count integer NOT NULL DEFAULT 0,review_status text NOT NULL DEFAULT 'NEEDS_REVIEW',
 last_verified_at timestamptz,created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(run_id,raw_company_id)
);
CREATE TABLE IF NOT EXISTS verification_claims (
 id text PRIMARY KEY,run_id text NOT NULL REFERENCES quality_runs(id),record_type text NOT NULL,
 raw_record_id text NOT NULL,field text NOT NULL,raw_value jsonb,proposed_value jsonb,
 subject_name text NOT NULL DEFAULT '',status text NOT NULL DEFAULT 'PENDING',reason text NOT NULL DEFAULT '',
 evidence_count integer NOT NULL DEFAULT 0,decision_version integer NOT NULL DEFAULT 0,
 context jsonb NOT NULL DEFAULT '{}',verified_at timestamptz,created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),UNIQUE(run_id,record_type,raw_record_id,field)
);
CREATE TABLE IF NOT EXISTS verification_searches (
 id text PRIMARY KEY,run_id text NOT NULL REFERENCES quality_runs(id),claim_id text REFERENCES verification_claims(id),
 job_id text,query text NOT NULL,provider text NOT NULL,status text NOT NULL,http_status integer,response_type text,
 results jsonb NOT NULL DEFAULT '[]',evidence_hash text NOT NULL,error text NOT NULL DEFAULT '',
 searched_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS verification_sources (
 id text PRIMARY KEY,run_id text NOT NULL REFERENCES quality_runs(id),url text NOT NULL,canonical_url text NOT NULL,
 title text NOT NULL DEFAULT '',publisher text NOT NULL DEFAULT '',published_at text,
 http_status integer,response_type text,access_status text NOT NULL,source_tier text NOT NULL DEFAULT 'UNCLASSIFIED',
 independence_group text NOT NULL,text_hash text NOT NULL,document jsonb NOT NULL DEFAULT '{}',
 raw_evidence_path text,accessed_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(run_id,canonical_url,text_hash)
);
CREATE TABLE IF NOT EXISTS verification_evidence (
 id text PRIMARY KEY,run_id text NOT NULL REFERENCES quality_runs(id),claim_id text NOT NULL REFERENCES verification_claims(id),
 source_id text NOT NULL REFERENCES verification_sources(id),field text NOT NULL,relation text NOT NULL,
 value jsonb,quote text NOT NULL,paragraph_id text NOT NULL,query text NOT NULL,
 independence_group text NOT NULL,independent_external boolean NOT NULL DEFAULT false,
 evidence_hash text NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),UNIQUE(claim_id,evidence_hash)
);
CREATE TABLE IF NOT EXISTS verification_decisions (
 id text PRIMARY KEY,claim_id text NOT NULL REFERENCES verification_claims(id),version integer NOT NULL,
 status text NOT NULL,value jsonb,reason text NOT NULL,evidence_ids jsonb NOT NULL DEFAULT '[]',
 agent_version text NOT NULL,manual_confirmed boolean NOT NULL DEFAULT false,created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(claim_id,version)
);
CREATE TABLE IF NOT EXISTS verified_funding_events (
 id text PRIMARY KEY,run_id text NOT NULL REFERENCES quality_runs(id),raw_funding_event_id text NOT NULL,
 verified_entity_id text REFERENCES verified_entities(id),status text NOT NULL DEFAULT 'PARTIALLY_VERIFIED',
 fields jsonb NOT NULL DEFAULT '{}',field_statuses jsonb NOT NULL DEFAULT '{}',evidence_ids jsonb NOT NULL DEFAULT '[]',
 event_fingerprint text,raw_group_refs jsonb NOT NULL DEFAULT '[]',updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(run_id,raw_funding_event_id)
);
CREATE TABLE IF NOT EXISTS quality_corrections (
 id text PRIMARY KEY,run_id text NOT NULL REFERENCES quality_runs(id),record_type text NOT NULL,raw_record_id text NOT NULL,
 field text NOT NULL,old_value jsonb,new_value jsonb,reason text NOT NULL,evidence_ids jsonb NOT NULL DEFAULT '[]',
 agent_version text NOT NULL,status text NOT NULL DEFAULT 'PROPOSED',manual_confirmed boolean NOT NULL DEFAULT false,
 corrected_at timestamptz NOT NULL DEFAULT now(),UNIQUE(run_id,record_type,raw_record_id,field,status)
);
CREATE TABLE IF NOT EXISTS human_review_tasks (
 id text PRIMARY KEY,run_id text NOT NULL REFERENCES quality_runs(id),record_type text NOT NULL,raw_record_id text NOT NULL,
 claim_id text REFERENCES verification_claims(id),reason text NOT NULL,conflict_values jsonb NOT NULL DEFAULT '[]',
 status text NOT NULL DEFAULT 'OPEN',created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(run_id,record_type,raw_record_id,reason)
);
CREATE INDEX IF NOT EXISTS verification_claim_status_idx ON verification_claims(run_id,status,record_type);
CREATE INDEX IF NOT EXISTS verification_evidence_claim_idx ON verification_evidence(claim_id);
CREATE INDEX IF NOT EXISTS quality_assessment_company_idx ON entity_assessments(raw_company_id,run_id);
