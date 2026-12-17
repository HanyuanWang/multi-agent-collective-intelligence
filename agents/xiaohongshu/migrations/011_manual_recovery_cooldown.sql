BEGIN;
SET LOCAL search_path=xhs_venture;
ALTER TABLE browser_state ADD COLUMN IF NOT EXISTS next_allowed_at timestamptz;
ALTER TABLE browser_state ADD COLUMN IF NOT EXISTS recovery_remaining integer NOT NULL DEFAULT 0;
INSERT INTO schema_migrations(name) VALUES('011_manual_recovery_cooldown') ON CONFLICT DO NOTHING;
COMMIT;
