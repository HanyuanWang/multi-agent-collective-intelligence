-- Additive repository identity resolutions; no candidate/version/evidence rewrite.
CREATE TABLE candidate_aliases (
 id text PRIMARY KEY,
 alias_candidate_id text UNIQUE NOT NULL REFERENCES research_candidates(id),
 canonical_candidate_id text NOT NULL REFERENCES research_candidates(id),
 repository_id text NOT NULL,
 canonical_url text NOT NULL,
 status text NOT NULL DEFAULT 'resolved' CHECK(status='resolved'),
 evidence jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 CHECK(alias_candidate_id<>canonical_candidate_id)
);
CREATE INDEX candidate_alias_canonical ON candidate_aliases(canonical_candidate_id);
CREATE TABLE candidate_alias_conflicts (
 id text PRIMARY KEY,
 alias_candidate_id text NOT NULL REFERENCES research_candidates(id),
 existing_canonical_candidate_id text NOT NULL REFERENCES research_candidates(id),
 proposed_canonical_candidate_id text NOT NULL REFERENCES research_candidates(id),
 repository_id text NOT NULL,
 canonical_url text NOT NULL,
 reason text NOT NULL,
 evidence jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(alias_candidate_id,existing_canonical_candidate_id,proposed_canonical_candidate_id)
);
