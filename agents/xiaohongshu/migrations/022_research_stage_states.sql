BEGIN;
SET LOCAL search_path=xhs_venture;
ALTER TABLE research_articles ADD COLUMN IF NOT EXISTS classification_status text NOT NULL DEFAULT 'pending';
ALTER TABLE research_articles ADD COLUMN IF NOT EXISTS structure_status text NOT NULL DEFAULT 'queued';
UPDATE research_articles SET classification_status=CASE WHEN method IN ('model_fulltext_classification','model_semantic_review') THEN 'completed' WHEN model_status='failed' THEN 'failed' ELSE 'pending' END,
 structure_status=CASE WHEN model_status='completed' AND classification IN ('valuable_research','technical_tutorial') THEN 'completed' WHEN model_status IN ('failed','deep_evidence_missing') THEN 'failed' WHEN classification NOT IN ('valuable_research','technical_tutorial') AND method<>'literal_screen_not_semantic_review' THEN 'not_applicable' ELSE 'queued' END;
INSERT INTO schema_migrations(name) VALUES('022_research_stage_states') ON CONFLICT DO NOTHING;
COMMIT;
