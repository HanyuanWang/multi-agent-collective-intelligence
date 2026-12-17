-- Additive data-delivery ledger. Never rewrites legacy article/business tables.
CREATE TABLE IF NOT EXISTS scope_versions (
 version_id text PRIMARY KEY, scope_hash text UNIQUE NOT NULL,
 parent_version_id text REFERENCES scope_versions(version_id),
 version_kind text NOT NULL CHECK(version_kind IN ('FROZEN','EXTENSION')),
 historical_start timestamptz NOT NULL, historical_end timestamptz NOT NULL,
 incremental_start timestamptz NOT NULL, timezone text NOT NULL DEFAULT 'Asia/Shanghai',
 registry_sha256 text NOT NULL, requirement_sha256 text NOT NULL,
 rules jsonb NOT NULL DEFAULT '{}', source_manifest jsonb NOT NULL,
 frozen_at timestamptz NOT NULL DEFAULT now(),
 CHECK(historical_start<historical_end), CHECK(incremental_start=historical_end)
);
CREATE TABLE IF NOT EXISTS scope_members (
 id text PRIMARY KEY, scope_version text NOT NULL REFERENCES scope_versions(version_id),
 member_key text NOT NULL, subject text NOT NULL, subject_group text NOT NULL,
 account_name text NOT NULL DEFAULT '', stable_id text NOT NULL DEFAULT '',
 aliases jsonb NOT NULL DEFAULT '[]', source_id text REFERENCES sources(id),
 priority text NOT NULL DEFAULT 'P1', applicability text NOT NULL,
 identity_status text NOT NULL, identity_evidence jsonb NOT NULL DEFAULT '{}',
 official_url text NOT NULL DEFAULT '', collection_channel text NOT NULL,
 permissions jsonb NOT NULL DEFAULT '{}', history_capability text NOT NULL DEFAULT 'TOTAL_UNKNOWN',
 fulltext_capability text NOT NULL DEFAULT 'UNTESTED', blocking_reason text NOT NULL DEFAULT '',
 snapshot jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(scope_version,member_key)
);
CREATE TABLE IF NOT EXISTS history_coverage (
 id text PRIMARY KEY, scope_version text NOT NULL REFERENCES scope_versions(version_id),
 account_id text NOT NULL REFERENCES scope_members(id), month text NOT NULL,
 range_start timestamptz NOT NULL, range_end timestamptz NOT NULL,
 status text NOT NULL DEFAULT 'UNPROCESSED' CHECK(status IN
 ('UNPROCESSED','TOTAL_UNKNOWN','PARTIAL','RESTRICTED','VERIFIABLE_COMPLETE')),
 discovered_count integer NOT NULL DEFAULT 0, published_total integer,
 proof jsonb NOT NULL DEFAULT '{}', blocking_reason text NOT NULL DEFAULT '',
 checked_at timestamptz, updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(account_id,month), CHECK(range_start<range_end)
);
CREATE TABLE IF NOT EXISTS directory_batches (
 id text PRIMARY KEY, scope_version text NOT NULL REFERENCES scope_versions(version_id),
 account_id text NOT NULL REFERENCES scope_members(id), provider text NOT NULL,
 query jsonb NOT NULL DEFAULT '{}', cursor jsonb, next_cursor jsonb,
 response jsonb NOT NULL, raw_response_path text NOT NULL DEFAULT '', raw_hash text NOT NULL,
 earliest_published_at timestamptz, latest_published_at timestamptz,
 end_basis text NOT NULL DEFAULT '', coverage_guarantee text NOT NULL DEFAULT 'unknown',
 status text NOT NULL DEFAULT 'PARTIAL', details jsonb NOT NULL DEFAULT '{}',
 observed_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS directory_articles (
 id text PRIMARY KEY, scope_version text NOT NULL REFERENCES scope_versions(version_id),
 account_id text NOT NULL REFERENCES scope_members(id), article_key text NOT NULL,
 review_id text NOT NULL DEFAULT '', url text NOT NULL DEFAULT '', title text NOT NULL DEFAULT '',
 publisher text NOT NULL DEFAULT '', author text NOT NULL DEFAULT '', published_at timestamptz,
 provider_visible_at timestamptz, first_discovered_at timestamptz NOT NULL DEFAULT now(),
 last_seen_at timestamptz NOT NULL DEFAULT now(), ingested_at timestamptz,
 temporal_class text NOT NULL CHECK(temporal_class IN ('HISTORICAL','INCREMENTAL','OUTSIDE','UNKNOWN')),
 relevance text NOT NULL DEFAULT 'PENDING' CHECK(relevance IN ('RELATED','UNRELATED','PENDING')),
 relevance_reason text NOT NULL DEFAULT '只有目录信息，尚待正文判定', relevance_evidence jsonb NOT NULL DEFAULT '{}',
 article_id text REFERENCES articles(id), batch_id text REFERENCES directory_batches(id),
 content_status text NOT NULL DEFAULT 'TITLE_ONLY', processing_status text NOT NULL DEFAULT 'PENDING',
 analysis_scope text NOT NULL DEFAULT '', acquisition_channel text NOT NULL DEFAULT '',
 storage_authorized boolean, permission_reason text NOT NULL DEFAULT '',
 raw_metadata jsonb NOT NULL DEFAULT '{}', UNIQUE(account_id,article_key)
);
CREATE TABLE IF NOT EXISTS directory_article_observations (
 id text PRIMARY KEY,directory_article_id text NOT NULL REFERENCES directory_articles(id),
 batch_id text REFERENCES directory_batches(id), metadata jsonb NOT NULL,
 observed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS directory_account_time_idx ON directory_articles(account_id,published_at);
CREATE INDEX IF NOT EXISTS directory_scope_state_idx ON directory_articles(scope_version,relevance,processing_status);
CREATE INDEX IF NOT EXISTS coverage_scope_idx ON history_coverage(scope_version,status);
CREATE INDEX IF NOT EXISTS batches_account_idx ON directory_batches(account_id,observed_at);
-- The frozen manifest is an append-only contract. Runtime capability/coverage
-- may advance separately; a new identity/window requires an extension version.
CREATE OR REPLACE FUNCTION forbid_scope_version_rewrite() RETURNS trigger AS $$
BEGIN
 RAISE EXCEPTION 'Frozen scope versions cannot be updated or deleted; create an extension';
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS frozen_scope_version_guard ON scope_versions;
CREATE TRIGGER frozen_scope_version_guard BEFORE UPDATE OR DELETE ON scope_versions
 FOR EACH ROW EXECUTE FUNCTION forbid_scope_version_rewrite();
CREATE OR REPLACE FUNCTION protect_frozen_scope_member_identity() RETURNS trigger AS $$
BEGIN
 IF TG_OP='DELETE' THEN
  RAISE EXCEPTION 'Frozen scope members cannot be deleted';
 END IF;
 IF (NEW.id,NEW.scope_version,NEW.member_key,NEW.subject,NEW.subject_group,NEW.account_name,NEW.stable_id,
     NEW.aliases,NEW.source_id,NEW.priority,NEW.applicability,NEW.snapshot)
    IS DISTINCT FROM
    (OLD.id,OLD.scope_version,OLD.member_key,OLD.subject,OLD.subject_group,OLD.account_name,OLD.stable_id,
     OLD.aliases,OLD.source_id,OLD.priority,OLD.applicability,OLD.snapshot) THEN
  RAISE EXCEPTION 'Frozen scope identity cannot change; create an extension';
 END IF;
 RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS frozen_scope_member_guard ON scope_members;
CREATE TRIGGER frozen_scope_member_guard BEFORE UPDATE OR DELETE ON scope_members
 FOR EACH ROW EXECUTE FUNCTION protect_frozen_scope_member_identity();
