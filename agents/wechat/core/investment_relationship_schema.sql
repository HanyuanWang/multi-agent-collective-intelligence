CREATE TABLE IF NOT EXISTS wechat_agent_business.investment_relationship_evidence(
 relationship_id text PRIMARY KEY,article_id text NOT NULL REFERENCES wechat_intelligence.articles,
 company_id text REFERENCES wechat_agent_business.companies,company_name text NOT NULL,
 investor_id text REFERENCES wechat_agent_business.investors,candidate_investor_id text REFERENCES wechat_agent_business.investors,
 attribution_status text NOT NULL,evidence_text text NOT NULL,start_offset integer NOT NULL,end_offset integer NOT NULL,
 content_hash text NOT NULL,extraction_method text NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),
 CHECK(start_offset>=0 AND end_offset>start_offset),CHECK(attribution_status!='SOURCE_REPORTED' OR investor_id IS NOT NULL));