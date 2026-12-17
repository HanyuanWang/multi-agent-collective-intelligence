BEGIN;
SET LOCAL search_path=xhs_venture;
CREATE TABLE IF NOT EXISTS candidate_field_reviews(
 id bigserial PRIMARY KEY,candidate_id uuid NOT NULL REFERENCES strict_lead_candidates(id),
 field text NOT NULL,claimed_value text,observed_value text,outcome text NOT NULL,
 source_id uuid NOT NULL REFERENCES verification_sources(id),quote text,locator text NOT NULL,
 review_round text NOT NULL,review_method text NOT NULL DEFAULT 'manual_public_source_read',
 checked_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(candidate_id,field,source_id,outcome,review_round));
CREATE INDEX IF NOT EXISTS candidate_field_reviews_candidate ON candidate_field_reviews(candidate_id,checked_at);
INSERT INTO schema_migrations(name) VALUES('014_candidate_field_reviews') ON CONFLICT DO NOTHING;
COMMIT;