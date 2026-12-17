BEGIN;
SET LOCAL search_path=xhs_venture;
CREATE TABLE IF NOT EXISTS verification_work(
 id bigserial PRIMARY KEY,work_key text UNIQUE NOT NULL,subject text NOT NULL,kind text NOT NULL,search_query text NOT NULL,
 status text NOT NULL DEFAULT 'queued',priority int NOT NULL DEFAULT 50,attempts int NOT NULL DEFAULT 0,
 source_rules jsonb NOT NULL DEFAULT '[]',context jsonb NOT NULL DEFAULT '{}',conclusion text,error text,
 created_at timestamptz NOT NULL DEFAULT now(),started_at timestamptz,finished_at timestamptz,lease_until timestamptz);
CREATE TABLE IF NOT EXISTS verification_work_events(work_id bigint NOT NULL REFERENCES verification_work,event_id uuid NOT NULL REFERENCES candidate_events,fields_hash text NOT NULL,PRIMARY KEY(work_id,event_id));
CREATE TABLE IF NOT EXISTS verification_searches(id bigserial PRIMARY KEY,query_key text NOT NULL,search_query text NOT NULL,provider text NOT NULL,results jsonb NOT NULL DEFAULT '[]',raw_response jsonb,error text,network_executed boolean NOT NULL DEFAULT false,at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS verification_search_key ON verification_searches(query_key,at);
CREATE TABLE IF NOT EXISTS verification_reads(id bigserial PRIMARY KEY,work_id bigint REFERENCES verification_work,url text NOT NULL,source_id uuid REFERENCES verification_sources,provider text NOT NULL,status text NOT NULL,error text,cache_hit boolean NOT NULL DEFAULT false,started_at timestamptz NOT NULL DEFAULT now(),finished_at timestamptz);
CREATE TABLE IF NOT EXISTS event_verification_results(id bigserial PRIMARY KEY,event_id uuid NOT NULL REFERENCES candidate_events,work_id bigint REFERENCES verification_work,fields_hash text NOT NULL,status text NOT NULL,core_status text NOT NULL,field_results jsonb NOT NULL,source_ids jsonb NOT NULL DEFAULT '[]',missing jsonb NOT NULL DEFAULT '[]',conflicts jsonb NOT NULL DEFAULT '[]',at timestamptz NOT NULL DEFAULT now(),UNIQUE(event_id,work_id,fields_hash));
CREATE TABLE IF NOT EXISTS event_field_checks(id bigserial PRIMARY KEY,result_id bigint NOT NULL REFERENCES event_verification_results,field text NOT NULL,claimed_value jsonb,observed_value jsonb,status text NOT NULL,source_id uuid REFERENCES verification_sources,quote text,source_char_start int,source_char_end int);
CREATE TABLE IF NOT EXISTS company_identity_checks(id bigserial PRIMARY KEY,company_id uuid NOT NULL REFERENCES companies,work_id bigint REFERENCES verification_work,status text NOT NULL,standard_name text,legal_name text,aliases jsonb NOT NULL DEFAULT '[]',sector text,source_id uuid REFERENCES verification_sources,quote text,source_char_start int,source_char_end int,scope text NOT NULL DEFAULT 'public_identity_not_registry_certification',at timestamptz NOT NULL DEFAULT now(),UNIQUE(company_id,source_id,scope));
ALTER TABLE companies ADD COLUMN IF NOT EXISTS standard_name text;
ALTER TABLE companies ADD COLUMN IF NOT EXISTS identity_status text NOT NULL DEFAULT 'UNVERIFIED';
ALTER TABLE companies ADD COLUMN IF NOT EXISTS identity_source_id uuid REFERENCES verification_sources;
ALTER TABLE investment_events ADD COLUMN IF NOT EXISTS verification_scope text;
ALTER TABLE investment_events ADD COLUMN IF NOT EXISTS announcement_date date;
ALTER TABLE technology_events ADD COLUMN IF NOT EXISTS claim_id uuid REFERENCES structured_claims;
CREATE UNIQUE INDEX IF NOT EXISTS technology_claim_unique ON technology_events(claim_id) WHERE claim_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS verification_work_queue ON verification_work(status,priority,created_at);
INSERT INTO schema_migrations(name) VALUES('018_verification_work') ON CONFLICT DO NOTHING;
COMMIT;
