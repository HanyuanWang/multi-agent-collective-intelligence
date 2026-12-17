-- Additive migration. Existing articles, research evidence and queues remain intact.
CREATE SCHEMA IF NOT EXISTS wechat_agent_business;
CREATE TABLE IF NOT EXISTS wechat_agent_business.agents (
 agent_id text PRIMARY KEY CHECK(agent_id IN ('research','investment')),
 name text NOT NULL, config jsonb NOT NULL DEFAULT '{}');
INSERT INTO wechat_agent_business.agents VALUES
 ('research','微信公众号AI行业研究 Agent','{}'),
 ('investment','微信公众号创投融资情报 Agent','{}') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS wechat_agent_business.whitelist (
 agent_id text REFERENCES wechat_agent_business.agents,
 whitelist_id text REFERENCES wechat_intelligence.alpha_whitelist_accounts,
 enabled boolean NOT NULL DEFAULT false, priority text NOT NULL DEFAULT 'P1',
 PRIMARY KEY(agent_id,whitelist_id));
CREATE TABLE IF NOT EXISTS wechat_agent_business.article_memberships (
 agent_id text REFERENCES wechat_agent_business.agents,
 article_id text REFERENCES wechat_intelligence.articles,
 classification jsonb NOT NULL DEFAULT '{}', classified_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(agent_id,article_id));
CREATE TABLE IF NOT EXISTS wechat_agent_business.collection_plans (
 plan_id text PRIMARY KEY, agent_id text NOT NULL REFERENCES wechat_agent_business.agents,
 request jsonb NOT NULL, status text NOT NULL DEFAULT 'QUEUED',
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS wechat_agent_business.shared_requests (
 request_key text PRIMARY KEY, arguments jsonb NOT NULL, status text NOT NULL DEFAULT 'QUEUED',
 response_path text, lease_until timestamptz, error text, attempts integer NOT NULL DEFAULT 0,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS wechat_agent_business.plan_requests (
 plan_id text REFERENCES wechat_agent_business.collection_plans,
 request_key text REFERENCES wechat_agent_business.shared_requests,
 checkpoint jsonb NOT NULL DEFAULT '{}', PRIMARY KEY(plan_id,request_key));
CREATE TABLE IF NOT EXISTS wechat_agent_business.companies (
 company_id text PRIMARY KEY, standard_name text NOT NULL UNIQUE,
 ai_track text, product text, team text, verification_status text NOT NULL DEFAULT 'SOURCE_REPORTED');
CREATE TABLE IF NOT EXISTS wechat_agent_business.company_aliases (
 alias text PRIMARY KEY, company_id text NOT NULL REFERENCES wechat_agent_business.companies);
CREATE TABLE IF NOT EXISTS wechat_agent_business.financing_events (
 event_id text PRIMARY KEY, company_id text NOT NULL REFERENCES wechat_agent_business.companies,
 dedupe_key text NOT NULL UNIQUE, round text, event_date text, announcement_date text,
 financing_amount text, currency text, cumulative_financing text, valuation text,
 registered_capital text, fund_use text, verification_status text NOT NULL DEFAULT 'SOURCE_REPORTED');
CREATE TABLE IF NOT EXISTS wechat_agent_business.investors (
 investor_id text PRIMARY KEY, name text NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS wechat_agent_business.company_investors (
 company_id text NOT NULL REFERENCES wechat_agent_business.companies,
 investor_id text NOT NULL REFERENCES wechat_agent_business.investors,
 event_id text NOT NULL REFERENCES wechat_agent_business.financing_events,
 role text NOT NULL DEFAULT 'UNDISCLOSED', PRIMARY KEY(event_id,investor_id));
CREATE TABLE IF NOT EXISTS wechat_agent_business.financing_evidence (
 evidence_id text PRIMARY KEY, event_id text NOT NULL REFERENCES wechat_agent_business.financing_events,
 article_id text NOT NULL REFERENCES wechat_intelligence.articles,
 field_name text NOT NULL, quote text NOT NULL, start_offset integer NOT NULL,
 end_offset integer NOT NULL, content_hash text NOT NULL,
 extraction_method text NOT NULL, UNIQUE(event_id,article_id,field_name,start_offset));
CREATE TABLE IF NOT EXISTS wechat_agent_business.research_extractions (
 article_id text PRIMARY KEY REFERENCES wechat_intelligence.articles,
 content_hash text NOT NULL, extraction jsonb NOT NULL,
 extracted_at timestamptz NOT NULL DEFAULT now());
CREATE OR REPLACE VIEW wechat_agent_business.research_articles AS
 SELECT a.* FROM wechat_intelligence.articles a JOIN wechat_agent_business.article_memberships m
 ON a.id=m.article_id WHERE m.agent_id='research';
CREATE OR REPLACE VIEW wechat_agent_business.investment_articles AS
 SELECT a.* FROM wechat_intelligence.articles a JOIN wechat_agent_business.article_memberships m
 ON a.id=m.article_id WHERE m.agent_id='investment';
ALTER TABLE wechat_agent_business.collection_plans ADD COLUMN IF NOT EXISTS checkpoint jsonb NOT NULL DEFAULT '{"account":0,"page":1,"item":0}';
ALTER TABLE wechat_agent_business.collection_plans ADD COLUMN IF NOT EXISTS result jsonb NOT NULL DEFAULT '{}';
ALTER TABLE wechat_agent_business.collection_plans ADD COLUMN IF NOT EXISTS error text;
ALTER TABLE wechat_agent_business.collection_plans ADD COLUMN IF NOT EXISTS attempts integer NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS wechat_agent_business.batch_items (
 plan_id text REFERENCES wechat_agent_business.collection_plans,
 request_key text REFERENCES wechat_agent_business.shared_requests,
 provider_article_id text NOT NULL, metadata jsonb NOT NULL,
 article_id text REFERENCES wechat_intelligence.articles,
 status text NOT NULL DEFAULT 'DISCOVERED', error text,
 updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(plan_id,request_key,provider_article_id));
ALTER TABLE wechat_agent_business.financing_events ADD COLUMN IF NOT EXISTS disclosure jsonb NOT NULL DEFAULT '{}';
ALTER TABLE wechat_agent_business.companies ADD COLUMN IF NOT EXISTS profile jsonb NOT NULL DEFAULT '{}';
CREATE TABLE IF NOT EXISTS wechat_agent_business.financing_disclosures (
 event_id text REFERENCES wechat_agent_business.financing_events,
 article_id text REFERENCES wechat_intelligence.articles,
 disclosure jsonb NOT NULL, content_hash text NOT NULL,
 PRIMARY KEY(event_id,article_id));
CREATE TABLE IF NOT EXISTS wechat_agent_business.company_profile_evidence (
 evidence_id text PRIMARY KEY,
 company_id text NOT NULL REFERENCES wechat_agent_business.companies,
 article_id text NOT NULL REFERENCES wechat_intelligence.articles,
 field_name text NOT NULL CHECK(field_name IN ('team','product','ai_track','founded_at','headquarters_city','registered_city','company_lifecycle','core_technology','application_scenario','proprietary_assets','commercial_progress','product_differentiation','competitive_evidence')),
 quote text NOT NULL,start_offset integer NOT NULL,end_offset integer NOT NULL,
 content_hash text NOT NULL,extraction_method text NOT NULL,
 verification_status text NOT NULL DEFAULT 'SOURCE_OBSERVATION',
 created_at timestamptz NOT NULL DEFAULT now());
