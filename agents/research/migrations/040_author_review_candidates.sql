-- Prospective, bounded author observations. Never auto-confirms a paper by name.
CREATE TABLE author_review_candidates (
 author_id uuid NOT NULL REFERENCES author_profiles(author_id),
 candidate_id text NOT NULL REFERENCES research_candidates(id),
 version_id text NOT NULL REFERENCES candidate_versions(id),
 status text NOT NULL DEFAULT 'needs_review' CHECK(status IN ('needs_review','confirmed','rejected')),
 match_basis text NOT NULL DEFAULT 'exact_byline_name_only_not_identity',
 created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(author_id,version_id)
);
CREATE INDEX author_review_candidate_lookup ON author_review_candidates(candidate_id,author_id);
CREATE OR REPLACE FUNCTION author_review_version_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM candidate_versions WHERE id=NEW.version_id AND candidate_id=NEW.candidate_id) THEN
   RAISE EXCEPTION 'Review candidate/version mismatch' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER author_review_version_check BEFORE INSERT OR UPDATE ON author_review_candidates FOR EACH ROW EXECUTE FUNCTION author_review_version_guard();
CREATE TRIGGER author_review_candidates_refresh AFTER INSERT OR UPDATE ON author_review_candidates FOR EACH ROW EXECUTE FUNCTION author_enqueue_refresh();
CREATE OR REPLACE FUNCTION author_observe_new_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 INSERT INTO author_review_candidates(author_id,candidate_id,version_id)
 SELECT DISTINCT a.author_id,NEW.candidate_id,NEW.id
 FROM author_profiles a WHERE a.identity_status='confirmed' AND
 (EXISTS(SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(NEW.metadata->'authors')='array' THEN NEW.metadata->'authors' ELSE '[]'::jsonb END) x
   WHERE lower(CASE WHEN jsonb_typeof(x)='string' THEN x#>>'{}' ELSE x->>'name' END)=lower(a.name))
 OR EXISTS(SELECT 1 FROM author_papers p WHERE p.paper_id=NEW.candidate_id AND p.author_id=a.author_id))
 ON CONFLICT DO NOTHING;
 RETURN NEW;
END $$;
CREATE TRIGGER author_new_version_observation AFTER INSERT ON candidate_versions FOR EACH ROW EXECUTE FUNCTION author_observe_new_version();
