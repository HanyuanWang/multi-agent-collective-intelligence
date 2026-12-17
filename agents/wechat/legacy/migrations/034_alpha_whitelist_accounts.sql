-- Exact user whitelist; separate metadata tables in existing main schema, no article replacement.
CREATE TABLE IF NOT EXISTS alpha_whitelist_accounts (
 whitelist_id text PRIMARY KEY, account_name text NOT NULL,
 account_type text NOT NULL, priority text NOT NULL, stage integer NOT NULL,
 matched_name text, biz text, identity_status text NOT NULL DEFAULT 'IDENTITY_PENDING',
 enabled boolean NOT NULL DEFAULT false, last_checked_at timestamptz,
 identity_evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
 created_at timestamptz NOT NULL DEFAULT now()
);
