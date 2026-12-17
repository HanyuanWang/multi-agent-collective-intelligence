CREATE SCHEMA IF NOT EXISTS wechat_research_scope;
CREATE TABLE IF NOT EXISTS wechat_research_scope.removals (
 record_type text NOT NULL,record_id text NOT NULL,batch_id text NOT NULL,
 reason text NOT NULL,removed_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(record_type,record_id));
CREATE OR REPLACE VIEW wechat_research_scope.articles AS SELECT a.* FROM wechat_intelligence.articles a WHERE a.source_kind='wechat' OR a.url ~* '^https?://mp[.]weixin[.]qq[.]com/';
CREATE OR REPLACE VIEW wechat_research_scope.article_leads AS SELECT l.* FROM wechat_intelligence.article_leads l WHERE l.source_kind='wechat' OR l.url ~* '^https?://mp[.]weixin[.]qq[.]com/' OR l.original_wechat_url ~* '^https?://mp[.]weixin[.]qq[.]com/' OR EXISTS(SELECT 1 FROM wechat_research_scope.articles a WHERE a.id=l.article_id);
CREATE OR REPLACE VIEW wechat_research_scope.research_documents AS SELECT d.* FROM wechat_intelligence.research_documents d WHERE
 (d.source_kind='wechat' OR d.url ~* '^https?://mp[.]weixin[.]qq[.]com/'
 OR EXISTS(SELECT 1 FROM wechat_research_scope.articles a WHERE a.id=d.source_article_id)
 OR EXISTS(SELECT 1 FROM wechat_research_scope.article_leads l WHERE l.id=d.source_lead_id))
 AND NOT EXISTS(SELECT 1 FROM wechat_research_scope.removals r WHERE r.record_type='DOCUMENT' AND r.record_id=d.id);
CREATE OR REPLACE VIEW wechat_research_scope.article_versions AS SELECT t.* FROM wechat_intelligence.article_versions t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.articles p WHERE p.id=t.article_id);
CREATE OR REPLACE VIEW wechat_research_scope.article_aliases AS SELECT t.* FROM wechat_intelligence.article_aliases t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.articles p WHERE p.id=t.article_id);
CREATE OR REPLACE VIEW wechat_research_scope.research_observations AS SELECT t.* FROM wechat_intelligence.research_observations t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.research_documents p WHERE p.id=t.document_id);
CREATE OR REPLACE VIEW wechat_research_scope.research_citations AS SELECT t.* FROM wechat_intelligence.research_citations t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.research_documents p WHERE p.id=t.document_id);
CREATE OR REPLACE VIEW wechat_research_scope.research_verification_links AS SELECT t.* FROM wechat_intelligence.research_verification_links t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.research_observations p WHERE p.id=t.observation_id);
CREATE OR REPLACE VIEW wechat_research_scope.rq_claims AS SELECT t.* FROM wechat_intelligence.rq_claims t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.research_documents p WHERE p.id=t.document_id);
CREATE OR REPLACE VIEW wechat_research_scope.rq_quantities AS SELECT t.* FROM wechat_intelligence.rq_quantities t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.rq_claims p WHERE p.research_id=t.research_id);
CREATE OR REPLACE VIEW wechat_research_scope.rq_claim_topics AS SELECT t.* FROM wechat_intelligence.rq_claim_topics t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.rq_claims p WHERE p.research_id=t.research_id);
CREATE OR REPLACE VIEW wechat_research_scope.rq_cases AS SELECT t.* FROM wechat_intelligence.rq_cases t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.rq_claims p WHERE p.research_id=t.research_id);
CREATE OR REPLACE VIEW wechat_research_scope.rq_external_evidence AS SELECT t.* FROM wechat_intelligence.rq_external_evidence t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.rq_cases p WHERE p.id=t.case_id);
CREATE OR REPLACE VIEW wechat_research_scope.rq_field_corrections AS SELECT t.* FROM wechat_intelligence.rq_field_corrections t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.rq_claims p WHERE p.research_id=t.research_id);
CREATE OR REPLACE VIEW wechat_research_scope.rq_rule_audits AS SELECT t.* FROM wechat_intelligence.rq_rule_audits t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.rq_claims p WHERE p.research_id=t.research_id);
CREATE OR REPLACE VIEW wechat_research_scope.rq_verification_backlog AS SELECT t.* FROM wechat_intelligence.rq_verification_backlog t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.rq_claims p WHERE p.research_id=t.research_id);
CREATE OR REPLACE VIEW wechat_research_scope.facts AS SELECT t.* FROM wechat_intelligence.facts t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.articles p WHERE p.id=t.article_id);
CREATE OR REPLACE VIEW wechat_research_scope.cq_active_documents AS SELECT t.* FROM wechat_intelligence.cq_active_documents t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.research_documents p WHERE p.id=t.id);
CREATE OR REPLACE VIEW wechat_research_scope.cq_active_observations AS SELECT t.* FROM wechat_intelligence.cq_active_observations t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.research_observations p WHERE p.id=t.id);
CREATE OR REPLACE VIEW wechat_research_scope.cq_active_claims AS SELECT t.* FROM wechat_intelligence.cq_active_claims t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.rq_claims p WHERE p.research_id=t.research_id);
CREATE OR REPLACE VIEW wechat_research_scope.cq_active_quantities AS SELECT t.* FROM wechat_intelligence.cq_active_quantities t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.rq_quantities p WHERE p.research_id=t.research_id);
CREATE OR REPLACE VIEW wechat_research_scope.cq_active_cases AS SELECT t.* FROM wechat_intelligence.cq_active_cases t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.rq_cases p WHERE p.id=t.id);
CREATE OR REPLACE VIEW wechat_research_scope.cq_active_external_evidence AS SELECT t.* FROM wechat_intelligence.cq_active_external_evidence t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.rq_external_evidence p WHERE p.id=t.id);
CREATE OR REPLACE VIEW wechat_research_scope.cq_active_citations AS SELECT t.* FROM wechat_intelligence.cq_active_citations t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.research_citations p WHERE p.id=t.id);
CREATE OR REPLACE VIEW wechat_research_scope.cq_active_verification_links AS SELECT t.* FROM wechat_intelligence.cq_active_verification_links t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.research_verification_links p WHERE p.id=t.id);
CREATE OR REPLACE VIEW wechat_research_scope.cq_active_facts AS SELECT t.* FROM wechat_intelligence.cq_active_facts t WHERE EXISTS(SELECT 1 FROM wechat_research_scope.facts p WHERE p.id=t.id);
CREATE OR REPLACE VIEW wechat_research_scope.industry_records AS SELECT * FROM wechat_research_scope.cq_active_facts WHERE track='industry';
CREATE OR REPLACE VIEW wechat_research_scope.startup_facts AS SELECT * FROM wechat_research_scope.cq_active_facts WHERE track='startup';

CREATE OR REPLACE VIEW wechat_research_scope.directory_articles AS
 SELECT d.* FROM wechat_intelligence.directory_articles d WHERE d.url ~* '^https?://mp[.]weixin[.]qq[.]com/' OR EXISTS(SELECT 1 FROM wechat_research_scope.articles a WHERE a.id=d.article_id);
CREATE OR REPLACE VIEW wechat_research_scope.extraction_runs AS
 SELECT e.* FROM wechat_intelligence.extraction_runs e WHERE EXISTS(SELECT 1 FROM wechat_research_scope.articles a WHERE a.id=e.article_id);
CREATE OR REPLACE VIEW wechat_research_scope.companies AS
 SELECT c.* FROM wechat_intelligence.companies c WHERE EXISTS(SELECT 1 FROM wechat_research_scope.cq_active_facts f WHERE f.entity_name=c.name);
CREATE OR REPLACE VIEW wechat_research_scope.cq_active_companies AS
 SELECT c.* FROM wechat_intelligence.cq_active_companies c JOIN wechat_research_scope.companies s USING(id);
CREATE OR REPLACE VIEW wechat_research_scope.funding_events AS
 SELECT e.* FROM wechat_intelligence.funding_events e WHERE EXISTS(SELECT 1 FROM wechat_research_scope.cq_active_facts f WHERE f.evidence_group=e.evidence_group);
CREATE OR REPLACE VIEW wechat_research_scope.cq_active_funding_events AS
 SELECT e.* FROM wechat_intelligence.cq_active_funding_events e JOIN wechat_research_scope.funding_events s USING(id);
CREATE OR REPLACE VIEW wechat_research_scope.people AS
 SELECT p.* FROM wechat_intelligence.people p WHERE EXISTS(SELECT 1 FROM wechat_research_scope.cq_active_facts f WHERE f.evidence_group=p.evidence_group);
CREATE OR REPLACE VIEW wechat_research_scope.cq_active_people AS
 SELECT p.* FROM wechat_intelligence.cq_active_people p JOIN wechat_research_scope.people s USING(id);
CREATE OR REPLACE VIEW wechat_research_scope.entity_assessments AS
 SELECT e.* FROM wechat_intelligence.entity_assessments e JOIN wechat_research_scope.companies c ON c.id=e.raw_company_id;
CREATE OR REPLACE VIEW wechat_research_scope.verified_entities AS
 SELECT e.* FROM wechat_intelligence.verified_entities e WHERE EXISTS(SELECT 1 FROM wechat_research_scope.entity_assessments a WHERE a.verified_entity_id=e.id);
CREATE OR REPLACE VIEW wechat_research_scope.verified_funding_events AS
 SELECT e.* FROM wechat_intelligence.verified_funding_events e JOIN wechat_research_scope.funding_events s ON s.id=e.raw_funding_event_id;
CREATE OR REPLACE VIEW wechat_research_scope.verification_claims AS
 SELECT v.* FROM wechat_intelligence.verification_claims v WHERE
 EXISTS(SELECT 1 FROM wechat_research_scope.companies c WHERE c.id=v.raw_record_id)
 OR EXISTS(SELECT 1 FROM wechat_research_scope.funding_events f WHERE f.id=v.raw_record_id)
 OR EXISTS(SELECT 1 FROM wechat_research_scope.articles a WHERE a.id=v.raw_record_id);
