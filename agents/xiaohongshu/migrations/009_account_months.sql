BEGIN;
SET LOCAL search_path=xhs_venture;
CREATE TABLE IF NOT EXISTS account_month_coverage(account_id text REFERENCES source_accounts,start_at date,end_at date,status text NOT NULL DEFAULT 'uncovered',reason text NOT NULL DEFAULT 'Account pagination and visible dates only; full historical total unknown',PRIMARY KEY(account_id,start_at));
INSERT INTO schema_migrations(name) VALUES('009_account_months') ON CONFLICT DO NOTHING;
COMMIT;
