-- Additive research-owned relationships. company_id references the shared registry
-- by contract, not a second company master. No financing facts are copied here.
CREATE TABLE research_company_registry_links (
 company_id text PRIMARY KEY,
 registry_namespace text NOT NULL,
 registry_record_id text NOT NULL,
 identity_evidence jsonb NOT NULL,
 verification_status text NOT NULL CHECK(verification_status IN ('confirmed','pending','conflict')),
 checked_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(registry_namespace,registry_record_id)
);
CREATE TABLE scholar_company_relationships (
 relationship_id uuid PRIMARY KEY,
 author_id uuid NOT NULL REFERENCES author_profiles(author_id),
 company_id text REFERENCES research_company_registry_links(company_id),
 source_fact_id uuid REFERENCES author_facts(fact_id),
 relationship_type text NOT NULL,
 startup_status text NOT NULL CHECK(startup_status IN ('FOUNDER_CONFIRMED','STARTUP_RELATED','STARTUP_CANDIDATE','NO_STARTUP_EVIDENCE','IDENTITY_UNCERTAIN')),
 relationship_evidence text,
 evidence_id uuid REFERENCES author_evidence(evidence_id),
 evidence_url text,
 evidence_published_at timestamptz,
 verification_status text NOT NULL,
 verified_at timestamptz,
 details jsonb NOT NULL DEFAULT '{}',
 updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(source_fact_id),
 CHECK(startup_status <> 'FOUNDER_CONFIRMED' OR
 (company_id IS NOT NULL AND evidence_id IS NOT NULL AND
 coalesce(length(trim(relationship_evidence)),0)>0 AND coalesce(length(trim(evidence_url)),0)>0 AND
 relationship_type IN ('FOUNDER','COFOUNDER') AND verification_status='confirmed' AND verified_at IS NOT NULL))
);
-- Several legacy systems may refer to one canonical company. Each external
-- identifier can map to only one canonical ID; preserve conflicts for review.
CREATE TABLE research_company_external_ids (
 company_id text NOT NULL REFERENCES research_company_registry_links(company_id),
 source_namespace text NOT NULL,
 external_id text NOT NULL,
 verification_status text NOT NULL CHECK(verification_status IN ('confirmed','pending','conflict')),
 identity_evidence jsonb NOT NULL,
 verified_at timestamptz,
 PRIMARY KEY(source_namespace,external_id)
);
CREATE INDEX research_company_external_lookup ON research_company_external_ids(company_id,verification_status);
CREATE INDEX scholar_startup_author ON scholar_company_relationships(author_id,startup_status);
CREATE INDEX scholar_startup_company ON scholar_company_relationships(company_id,startup_status);
CREATE TABLE company_research_outputs (
 association_id uuid PRIMARY KEY,
 company_id text NOT NULL REFERENCES research_company_registry_links(company_id),
 author_id uuid REFERENCES author_profiles(author_id),
 paper_id text REFERENCES research_candidates(id),
 output_type text NOT NULL,
 output_key text NOT NULL,
 title text NOT NULL,
 source_url text,
 relationship_type text NOT NULL CHECK(relationship_type IN ('DIRECT_TECH_TRANSFER','COMPANY_REFERENCED','FOUNDER_RESEARCH','THEMATIC_RELATED')),
 evidence_ids uuid[] NOT NULL DEFAULT '{}',
 verification_status text NOT NULL,
 details jsonb NOT NULL DEFAULT '{}',
 updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(company_id,output_type,output_key,relationship_type),
 CHECK(relationship_type NOT IN ('DIRECT_TECH_TRANSFER','COMPANY_REFERENCED') OR cardinality(evidence_ids)>0)
);
CREATE INDEX company_outputs_paper ON company_research_outputs(paper_id);
CREATE TABLE company_technology_profiles (
 company_id text PRIMARY KEY REFERENCES research_company_registry_links(company_id),
 core_product jsonb, core_technology jsonb, technical_route jsonb,
 application_scenario jsonb, commercialization_status jsonb,
 technical_advantage jsonb, proprietary_assets jsonb, founder_advantage jsonb,
 product_differentiation jsonb, commercial_progress jsonb, moat_evidence jsonb,
 updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE scholar_startup_verification_logs (
 log_id bigserial PRIMARY KEY, source_fact_id uuid REFERENCES author_facts(fact_id),
 relationship_id uuid REFERENCES scholar_company_relationships(relationship_id),
 rule_version text NOT NULL, source_hash text NOT NULL,
 decision text NOT NULL, reasons jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(source_fact_id,rule_version,source_hash)
);
CREATE VIEW confirmed_research_startup_relationships AS
 SELECT r.* FROM scholar_company_relationships r
 JOIN research_company_registry_links c USING(company_id)
 WHERE r.startup_status='FOUNDER_CONFIRMED' AND c.verification_status='confirmed';
-- Derived read model only; company master and financing events remain external.
CREATE TABLE research_startup_snapshots (
 company_id text PRIMARY KEY REFERENCES research_company_registry_links(company_id),
 document jsonb NOT NULL,
 source_revision text NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE company_sector_classifications (
 company_id text PRIMARY KEY REFERENCES research_company_registry_links(company_id),
 primary_sector text CHECK(primary_sector IN ('embodied','science','agent','models','infrastructure','devtools','enterprise','vertical','other')),
 classification_status text NOT NULL CHECK(classification_status IN ('confirmed','PRIMARY_SECTOR_PENDING','conflict')),
 technology_tags text[] NOT NULL DEFAULT '{}',
 rationale text, evidence_id uuid REFERENCES author_evidence(evidence_id),
 source_url text, evidence_quote text,
 taxonomy_version text NOT NULL,
 classified_at timestamptz NOT NULL DEFAULT now(),
 CHECK(classification_status<>'confirmed' OR (primary_sector IS NOT NULL AND evidence_id IS NOT NULL
  AND coalesce(length(trim(evidence_quote)),0)>0 AND coalesce(length(trim(source_url)),0)>0))
);
