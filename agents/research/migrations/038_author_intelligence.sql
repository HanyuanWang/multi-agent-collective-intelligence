-- Additive author foundation. Original papers, search and observations remain intact.
CREATE TABLE IF NOT EXISTS author_profiles (
 author_id uuid PRIMARY KEY,
 name text NOT NULL,
 name_aliases jsonb NOT NULL DEFAULT '[]',
 personal_website text,
 research_topics text[] NOT NULL DEFAULT '{}',
 primary_topic text CHECK(primary_topic IN ('rsi','robotics','science')),
 identity_status text NOT NULL DEFAULT 'needs_review'
   CHECK(identity_status IN ('needs_review','confirmed','disputed')),
 last_verified_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS author_name_lookup ON author_profiles(lower(name));
CREATE INDEX IF NOT EXISTS author_topic_lookup ON author_profiles USING gin(research_topics);
CREATE TABLE IF NOT EXISTS author_evidence (
 evidence_id uuid PRIMARY KEY,
 source_url text NOT NULL,
 checked_at timestamptz NOT NULL,
 quote text NOT NULL CHECK(length(btrim(quote))>0),
 snapshot_text text NOT NULL,
 source_sha256 text NOT NULL CHECK(source_sha256 ~ '^[a-f0-9]{64}$'),
 source_claim_type text NOT NULL,
 locator jsonb NOT NULL DEFAULT '{}',
 source_review_status text NOT NULL DEFAULT 'pending' CHECK(source_review_status IN ('pending','reviewed','rejected')),
 CHECK(position(quote in snapshot_text)>0),
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS author_identity_claims (
 claim_id uuid PRIMARY KEY,
 author_id uuid NOT NULL REFERENCES author_profiles(author_id),
 provider text NOT NULL CHECK(provider IN ('orcid','openalex','semantic_scholar','official_website')),
 external_id text NOT NULL,
 evidence_id uuid NOT NULL REFERENCES author_evidence(evidence_id),
 status text NOT NULL DEFAULT 'needs_review' CHECK(status IN ('needs_review','confirmed','disputed')),
 UNIQUE(author_id,provider,external_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS author_confirmed_identity ON author_identity_claims(provider,external_id) WHERE status='confirmed';
CREATE TABLE IF NOT EXISTS author_papers (
 author_id uuid NOT NULL REFERENCES author_profiles(author_id),
 paper_id text NOT NULL REFERENCES research_candidates(id),
 source_candidate_id text NOT NULL REFERENCES research_candidates(id),
 source_version_id text NOT NULL REFERENCES candidate_versions(id),
 author_position integer NOT NULL CHECK(author_position>0),
 evidence_id uuid NOT NULL REFERENCES author_evidence(evidence_id),
 binding_status text NOT NULL DEFAULT 'needs_review' CHECK(binding_status IN ('needs_review','confirmed','disputed')),
 publication_status text NOT NULL DEFAULT 'unverified',
 updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(author_id,paper_id)
);
CREATE INDEX IF NOT EXISTS author_paper_reverse ON author_papers(paper_id,binding_status);
CREATE OR REPLACE FUNCTION author_check_paper_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM candidate_versions WHERE id=NEW.source_version_id AND candidate_id=NEW.source_candidate_id) THEN
   RAISE EXCEPTION 'Author paper source version belongs to a different candidate' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER author_paper_version_guard BEFORE INSERT OR UPDATE ON author_papers
 FOR EACH ROW EXECUTE FUNCTION author_check_paper_version();
CREATE TABLE IF NOT EXISTS author_identity_decisions (
 decision_id uuid PRIMARY KEY,
 author_id uuid NOT NULL REFERENCES author_profiles(author_id),
 decision text NOT NULL,
 evidence_ids uuid[] NOT NULL DEFAULT '{}',
 reasons jsonb NOT NULL DEFAULT '[]',
 rule_version text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
