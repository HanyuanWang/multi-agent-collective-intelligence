-- Additive business extension: shared raw article storage is untouched.
CREATE TABLE IF NOT EXISTS wechat_agent_business.company_sector_audit (
 audit_id bigserial PRIMARY KEY, company_id text NOT NULL REFERENCES wechat_agent_business.companies(company_id),
 old_value jsonb NOT NULL, new_value jsonb NOT NULL, method text NOT NULL, changed_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS wechat_agent_business.sector_dictionary (
 sector_id text PRIMARY KEY, label text NOT NULL UNIQUE, version text NOT NULL DEFAULT '2026-11-19');
INSERT INTO wechat_agent_business.sector_dictionary(sector_id,label) VALUES
 ('embodied','具身智能'),('science','AI for Science'),('agent','AI Agent与自进化'),
 ('models','AI基础模型'),('infrastructure','AI芯片与基础设施'),('devtools','AI开发工具'),
 ('enterprise','企业级AI应用'),('vertical','垂直行业AI'),('other','其他AI技术') ON CONFLICT DO NOTHING;
ALTER TABLE wechat_agent_business.companies ADD COLUMN IF NOT EXISTS primary_sector text REFERENCES wechat_agent_business.sector_dictionary(sector_id);
ALTER TABLE wechat_agent_business.companies ADD COLUMN IF NOT EXISTS sector_status text NOT NULL DEFAULT 'PRIMARY_SECTOR_PENDING';
ALTER TABLE wechat_agent_business.companies ADD COLUMN IF NOT EXISTS technology_tags jsonb NOT NULL DEFAULT '[]';
ALTER TABLE wechat_agent_business.companies ADD COLUMN IF NOT EXISTS sector_evidence jsonb NOT NULL DEFAULT '{}';
CREATE TABLE IF NOT EXISTS wechat_agent_business.investment_sources (
 source_id text PRIMARY KEY,
 investor_id text NOT NULL REFERENCES wechat_agent_business.investors(investor_id),
 investor_aliases jsonb NOT NULL DEFAULT '[]',
 origin text NOT NULL,
 candidate_account_name text,
 whitelist_id text REFERENCES wechat_intelligence.alpha_whitelist_accounts(whitelist_id),
 official_website text,
 priority text NOT NULL CHECK(priority IN ('P0','P1','P2')),
 account_status text NOT NULL DEFAULT 'IDENTITY_PENDING',
 official_identity_status text NOT NULL DEFAULT 'UNREVIEWED',
 identity_evidence jsonb NOT NULL DEFAULT '[]',
 enabled boolean NOT NULL DEFAULT false,
 is_active boolean,
 last_article_at timestamptz,
 last_success_at timestamptz,
 added_at timestamptz NOT NULL DEFAULT now(), last_checked_at timestamptz,
 CHECK(NOT enabled OR (whitelist_id IS NOT NULL AND official_identity_status='VERIFIED')),
 UNIQUE(investor_id,whitelist_id));
CREATE TABLE IF NOT EXISTS wechat_agent_business.source_verification_logs (
 log_id text PRIMARY KEY,source_id text NOT NULL REFERENCES wechat_agent_business.investment_sources,
 checked_at timestamptz NOT NULL DEFAULT now(),action text NOT NULL,
 evidence jsonb NOT NULL DEFAULT '{}', result text NOT NULL);
CREATE TABLE IF NOT EXISTS wechat_agent_business.source_discovery_evidence (
 investor_id text NOT NULL REFERENCES wechat_agent_business.investors,
 article_id text NOT NULL REFERENCES wechat_intelligence.articles,
 event_id text REFERENCES wechat_agent_business.financing_events,
 evidence_text text NOT NULL,start_offset integer NOT NULL,end_offset integer NOT NULL,
 content_hash text NOT NULL,discovered_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(investor_id,article_id,start_offset));
CREATE TABLE IF NOT EXISTS wechat_agent_business.article_financing_classifications (
 article_id text PRIMARY KEY REFERENCES wechat_intelligence.articles,
 content_hash text NOT NULL,category text NOT NULL CHECK(category IN ('A','B','C','D')),
 labels jsonb NOT NULL DEFAULT '[]',reasons jsonb NOT NULL DEFAULT '[]',
 extraction_method text NOT NULL, classified_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS wechat_agent_business.article_company_mentions (
 mention_id text PRIMARY KEY,article_id text NOT NULL REFERENCES wechat_intelligence.articles,
 company_id text REFERENCES wechat_agent_business.companies,
 company_name text NOT NULL,mention_type text NOT NULL,
 evidence_text text NOT NULL,start_offset integer NOT NULL,end_offset integer NOT NULL,
 content_hash text NOT NULL,status text NOT NULL DEFAULT 'CANDIDATE',
 extracted_at timestamptz NOT NULL DEFAULT now(),extraction_method text NOT NULL,
 CHECK(start_offset>=0 AND end_offset>start_offset));
CREATE TABLE IF NOT EXISTS wechat_agent_business.financing_evidence_assessments (
 evidence_id text PRIMARY KEY REFERENCES wechat_agent_business.financing_evidence,
 evidence_grade text NOT NULL CHECK(evidence_grade IN ('E1','E2','E3','E4')),
 financing_explicit boolean NOT NULL DEFAULT false,
 independent_support_status text NOT NULL DEFAULT 'NOT_VERIFIED',
 company_identity_status text NOT NULL DEFAULT 'IDENTITY_PENDING',
 conflict_status text NOT NULL DEFAULT 'NOT_CHECKED',
 body_status text NOT NULL,source_type text NOT NULL,
 rationale jsonb NOT NULL DEFAULT '{}', assessed_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS wechat_agent_business.company_registry_links (
 company_id text NOT NULL REFERENCES wechat_agent_business.companies,
 registry text NOT NULL,registry_company_id text NOT NULL,
 match_status text NOT NULL,match_basis text NOT NULL,evidence jsonb NOT NULL DEFAULT '{}',
 reviewed_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(company_id,registry,registry_company_id));
CREATE TABLE IF NOT EXISTS wechat_agent_business.financing_conflicts (
 conflict_id text PRIMARY KEY,event_id text REFERENCES wechat_agent_business.financing_events,
 field_name text NOT NULL,observations jsonb NOT NULL,status text NOT NULL DEFAULT 'REVIEW_PENDING',
 created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS wechat_agent_business.weekly_collection_runs (
 run_id text PRIMARY KEY,week_start date NOT NULL UNIQUE,scheduled_for timestamptz NOT NULL,
 status text NOT NULL DEFAULT 'QUEUED',plan_ids jsonb NOT NULL DEFAULT '[]',
 checkpoint jsonb NOT NULL DEFAULT '{}',result jsonb NOT NULL DEFAULT '{}',
 call_budget integer NOT NULL CHECK(call_budget BETWEEN 1 AND 100),actual_cost numeric,
 cost_status text NOT NULL DEFAULT 'NOT_REPORTED',error text,
 created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS wechat_agent_business.business_extraction_jobs (
 article_id text PRIMARY KEY REFERENCES wechat_intelligence.articles,content_hash text NOT NULL,
 batch_key text,status text NOT NULL DEFAULT 'QUEUED',attempts integer NOT NULL DEFAULT 0,
 checkpoint jsonb NOT NULL DEFAULT '{}',error text,updated_at timestamptz NOT NULL DEFAULT now());
