BEGIN;
SET LOCAL search_path=xhs_venture;
ALTER TABLE research_topics ADD COLUMN IF NOT EXISTS topic_type text NOT NULL DEFAULT 'sector';
ALTER TABLE research_articles ADD COLUMN IF NOT EXISTS theme_summary text;
ALTER TABLE research_articles ADD COLUMN IF NOT EXISTS theme_basis text;
CREATE TABLE IF NOT EXISTS research_article_topics(note_id text NOT NULL REFERENCES raw_notes,topic_id bigint NOT NULL REFERENCES research_topics,claim_id text REFERENCES research_claims,basis text NOT NULL,PRIMARY KEY(note_id,topic_id));
INSERT INTO schema_migrations(name) VALUES('023_research_topic_index') ON CONFLICT DO NOTHING;
COMMIT;
