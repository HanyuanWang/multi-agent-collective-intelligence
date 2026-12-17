-- Existing deployments build this index CONCURRENTLY before recording this migration.
CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;
CREATE INDEX IF NOT EXISTS reference_research_search_trgm_idx ON research_documents USING gin (search_text public.gin_trgm_ops);