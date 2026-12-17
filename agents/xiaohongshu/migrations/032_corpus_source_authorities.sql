CREATE TABLE IF NOT EXISTS corpus_source_authorities (
 host text PRIMARY KEY, publisher text NOT NULL, authority text NOT NULL,
 proof_source_id uuid NOT NULL REFERENCES verification_sources, proof_quote text NOT NULL,
 checked_at timestamptz NOT NULL DEFAULT now(), reason text NOT NULL
);
