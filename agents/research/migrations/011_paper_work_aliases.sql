-- Additive paper identity only. All source candidates and versions remain intact.
CREATE TABLE paper_identifier_claims (
 id text PRIMARY KEY, claim_key text UNIQUE NOT NULL,
 candidate_id text NOT NULL REFERENCES research_candidates(id),
 version_id text REFERENCES candidate_versions(id),
 identifier_type text NOT NULL CHECK(identifier_type IN ('doi','arxiv')),
 identifier_value text NOT NULL, evidence jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX paper_identifier_lookup ON paper_identifier_claims(identifier_type,identifier_value);
CREATE INDEX paper_identifier_candidate ON paper_identifier_claims(candidate_id);
CREATE TABLE paper_work_aliases (
 id text PRIMARY KEY, alias_candidate_id text UNIQUE NOT NULL REFERENCES research_candidates(id),
 canonical_candidate_id text NOT NULL REFERENCES research_candidates(id),
 status text NOT NULL CHECK(status IN ('resolved','needs_review')),
 rule_version text NOT NULL, evidence jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now(),
 CHECK(alias_candidate_id<>canonical_candidate_id)
);
CREATE INDEX paper_work_alias_target ON paper_work_aliases(canonical_candidate_id,status);
CREATE TABLE paper_work_alias_events (
 id text PRIMARY KEY,event_key text UNIQUE NOT NULL,
 alias_candidate_id text NOT NULL REFERENCES research_candidates(id),
 canonical_candidate_id text NOT NULL REFERENCES research_candidates(id),
 previous_canonical_candidate_id text REFERENCES research_candidates(id),
 status text NOT NULL CHECK(status IN ('resolved','needs_review')),
 rule_version text NOT NULL,evidence jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE paper_work_conflicts (
 id text PRIMARY KEY,conflict_key text UNIQUE NOT NULL,
 reason text NOT NULL,status text NOT NULL DEFAULT 'needs_review' CHECK(status='needs_review'),
 candidate_ids jsonb NOT NULL,evidence jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
-- Deferred checks permit a proven group to move atomically to an arXiv root.
-- A resolved target must itself be a root: this also prevents every cycle.
CREATE FUNCTION check_paper_work_aliases() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF EXISTS(SELECT 1 FROM paper_work_aliases a JOIN paper_work_aliases b
   ON a.canonical_candidate_id=b.alias_candidate_id
   WHERE a.status='resolved' AND b.status='resolved') THEN
  RAISE EXCEPTION 'Resolved paper aliases must be flat and acyclic';
 END IF;
 IF EXISTS(SELECT 1 FROM paper_work_aliases a
   JOIN research_candidates x ON x.id=a.alias_candidate_id
   JOIN research_candidates y ON y.id=a.canonical_candidate_id
   WHERE x.kind<>'paper' OR y.kind<>'paper') THEN
  RAISE EXCEPTION 'Paper aliases require paper candidates';
 END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER paper_work_alias_integrity
 AFTER INSERT OR UPDATE ON paper_work_aliases
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_paper_work_aliases();
