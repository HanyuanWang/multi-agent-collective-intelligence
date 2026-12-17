-- Reuse existing author identity. External bibliography does not invent local paper IDs.
ALTER TABLE author_papers ADD COLUMN IF NOT EXISTS verified_authors jsonb;
CREATE TABLE IF NOT EXISTS author_external_works (
 author_id uuid NOT NULL REFERENCES author_profiles(author_id),work_key text NOT NULL,
 metadata jsonb NOT NULL,evidence_ids uuid[] NOT NULL,
 binding_status text NOT NULL CHECK(binding_status IN ('confirmed','needs_review','disputed')),
 updated_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(author_id,work_key)
);
CREATE TABLE IF NOT EXISTS author_coauthor_identity_reviews (
 subject_author_id uuid NOT NULL REFERENCES author_profiles(author_id),
 collaborator_author_id uuid NOT NULL REFERENCES author_profiles(author_id),
 evidence_ids uuid[] NOT NULL, supporting_paper_ids text[] NOT NULL,
 verification_status text NOT NULL CHECK(verification_status IN ('verified','needs_review','conflict')),
 updated_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(subject_author_id,collaborator_author_id)
);
