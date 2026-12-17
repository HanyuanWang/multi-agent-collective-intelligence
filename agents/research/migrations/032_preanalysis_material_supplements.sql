-- Missing abstract repair adds a new pinned material, never edits source versions.
CREATE TABLE preanalysis_material_supplements (
 id text PRIMARY KEY, identity_key text UNIQUE NOT NULL,
 candidate_id text NOT NULL REFERENCES research_candidates(id),
 metadata_version_id text NOT NULL REFERENCES candidate_versions(id),
 source_url text NOT NULL, source_version text NOT NULL, abstract text NOT NULL,
 locator jsonb NOT NULL, raw_path text NOT NULL, raw_sha256 text NOT NULL,
 acquired_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX preanalysis_supplement_candidate ON preanalysis_material_supplements(candidate_id,metadata_version_id,acquired_at DESC);
CREATE TRIGGER preanalysis_supplements_immutable BEFORE UPDATE OR DELETE ON preanalysis_material_supplements
 FOR EACH ROW EXECUTE FUNCTION preanalysis_append_only();
