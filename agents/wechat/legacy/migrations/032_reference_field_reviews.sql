-- Append-only field reviews. Does not mutate any original article, quote or rq claim.
CREATE TABLE IF NOT EXISTS reference_field_review_imports(
 id text PRIMARY KEY,packet_hash text NOT NULL UNIQUE,source_path text NOT NULL,
 batch_id text NOT NULL,review_count integer NOT NULL CHECK(review_count>0),
 receipt jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS reference_field_reviews(
 id text PRIMARY KEY,import_id text NOT NULL REFERENCES reference_field_review_imports(id),
 review_key text NOT NULL,evidence_id text NOT NULL,article_id text NOT NULL REFERENCES articles(id),
 article_version integer NOT NULL CHECK(article_version>0),source_url text NOT NULL,
 original_evidence text NOT NULL,anchor_location jsonb NOT NULL,
 field_name text NOT NULL,field_quote text NOT NULL,field_location jsonb NOT NULL,
 original_value jsonb NOT NULL,reviewed_value jsonb,
 outcome text NOT NULL CHECK(outcome IN ('UNVERIFIED','ACCESS_FAILED','PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED','FORECAST_SOURCE_CONFIRMED','OPINION_ATTRIBUTED','CONFLICT')),
 claim_kind text NOT NULL,reason text NOT NULL,uncovered_scope text NOT NULL,comparison jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),UNIQUE(import_id,review_key),
 CHECK(length(field_quote) BETWEEN 1 AND 400),
 CHECK(position(field_quote in original_evidence)>0));
CREATE INDEX IF NOT EXISTS reference_field_reviews_evidence_idx ON reference_field_reviews(evidence_id,created_at DESC,id);
CREATE TABLE IF NOT EXISTS reference_field_review_evidence(
 id text PRIMARY KEY,review_id text NOT NULL REFERENCES reference_field_reviews(id),
 source jsonb NOT NULL,quote text NOT NULL,location jsonb NOT NULL,
 relation text NOT NULL CHECK(relation IN ('SUPPORTS','CONFLICTS','CONTEXT')),
 independence_group text NOT NULL DEFAULT '',reason text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS reference_field_review_evidence_review_idx ON reference_field_review_evidence(review_id);
CREATE OR REPLACE FUNCTION reference_field_reviews_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'reference field reviews are append-only; append a new review instead';
END;
$$;
CREATE TRIGGER reference_field_imports_immutable BEFORE UPDATE OR DELETE ON reference_field_review_imports
 FOR EACH ROW EXECUTE FUNCTION reference_field_reviews_append_only();
CREATE TRIGGER reference_field_reviews_immutable BEFORE UPDATE OR DELETE ON reference_field_reviews
 FOR EACH ROW EXECUTE FUNCTION reference_field_reviews_append_only();
CREATE TRIGGER reference_field_edges_immutable BEFORE UPDATE OR DELETE ON reference_field_review_evidence
 FOR EACH ROW EXECUTE FUNCTION reference_field_reviews_append_only();
CREATE TRIGGER reference_field_imports_no_truncate BEFORE TRUNCATE ON reference_field_review_imports
 FOR EACH STATEMENT EXECUTE FUNCTION reference_field_reviews_append_only();
CREATE TRIGGER reference_field_reviews_no_truncate BEFORE TRUNCATE ON reference_field_reviews
 FOR EACH STATEMENT EXECUTE FUNCTION reference_field_reviews_append_only();
CREATE TRIGGER reference_field_edges_no_truncate BEFORE TRUNCATE ON reference_field_review_evidence
 FOR EACH STATEMENT EXECUTE FUNCTION reference_field_reviews_append_only();
