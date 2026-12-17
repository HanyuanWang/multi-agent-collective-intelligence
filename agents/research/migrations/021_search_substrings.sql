-- pg_trgm is a trusted PostgreSQL extension. Online deployment first builds and
-- validates these indexes concurrently with scripts/optimize_search_indexes.py.
-- Fresh databases/test schemas use ordinary transactional migration DDL.
CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;
CREATE INDEX IF NOT EXISTS candidate_title_substring ON research_candidates USING gin (title public.gin_trgm_ops);
CREATE INDEX IF NOT EXISTS candidate_normalized_title_substring ON research_candidates USING gin (regexp_replace(lower(title),'[^[:alnum:]]','','g') public.gin_trgm_ops);
CREATE INDEX IF NOT EXISTS candidate_url_substring ON research_candidates USING gin (canonical_url public.gin_trgm_ops);
CREATE INDEX IF NOT EXISTS version_title_substring ON candidate_versions USING gin ((metadata->>'title') public.gin_trgm_ops);
CREATE INDEX IF NOT EXISTS version_normalized_title_substring ON candidate_versions USING gin (regexp_replace(lower(metadata->>'title'),'[^[:alnum:]]','','g') public.gin_trgm_ops);
CREATE INDEX IF NOT EXISTS entity_name_substring ON research_entities USING gin (name public.gin_trgm_ops);
