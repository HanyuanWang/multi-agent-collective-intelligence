-- Production built and verified online; additive field-search indexes.
CREATE INDEX IF NOT EXISTS candidate_title_terms ON research_candidates USING gin (to_tsvector('simple',title));
CREATE INDEX IF NOT EXISTS candidate_author_terms ON research_candidates USING gin (to_tsvector('simple',COALESCE(metadata->'authors','[]'::jsonb)::text));
CREATE INDEX IF NOT EXISTS candidate_source_categories ON research_candidates USING gin (COALESCE(metadata->'categories','[]'::jsonb));
CREATE INDEX IF NOT EXISTS candidate_doi_exact ON research_candidates (lower(COALESCE(metadata->>'doi',metadata->>'DOI')));
CREATE INDEX IF NOT EXISTS candidate_url_exact ON research_candidates (lower(rtrim(canonical_url,'/')));
