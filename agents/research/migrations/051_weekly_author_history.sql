CREATE INDEX IF NOT EXISTS weekly_scholar_items_author_history ON weekly_scholar_items(author_id,completed_at DESC);
