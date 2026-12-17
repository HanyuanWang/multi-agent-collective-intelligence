-- Some deployed databases applied 006 before its timestamp fields were added.
-- This forward-only repair is safe for both that database and fresh installs.
ALTER TABLE paper_index_state ADD COLUMN IF NOT EXISTS last_source_check_at timestamptz;
ALTER TABLE paper_index_state ADD COLUMN IF NOT EXISTS normalized_at timestamptz NOT NULL DEFAULT now();
