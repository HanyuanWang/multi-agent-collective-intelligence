BEGIN;
SET LOCAL search_path=xhs_venture;
CREATE TABLE IF NOT EXISTS research_facts(id text PRIMARY KEY,claim_id text NOT NULL REFERENCES research_claims,source_id uuid NOT NULL REFERENCES verification_sources,metric text NOT NULL,value jsonb NOT NULL,unit text NOT NULL,period text NOT NULL,scope text NOT NULL,status text NOT NULL CHECK(status LIKE 'VERIFIED_%'),quote text NOT NULL,locator text NOT NULL,run_id text NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS research_facts_claim_idx ON research_facts(claim_id);
INSERT INTO schema_migrations(name) VALUES('025_research_facts') ON CONFLICT DO NOTHING;
COMMIT;
