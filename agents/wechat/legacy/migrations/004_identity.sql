-- Observations supplement the frozen scope; no automatic identity reassignment.
CREATE TABLE IF NOT EXISTS source_identity_observations (
 id text PRIMARY KEY, member_id text NOT NULL REFERENCES scope_members(id),
 scope_version text NOT NULL REFERENCES scope_versions(version_id),
 request_url text NOT NULL DEFAULT '', actual_url text NOT NULL DEFAULT '',
 state text NOT NULL CHECK(state IN ('CORROBORATED_EXISTING_IDENTITY','CANDIDATE_LINKS',
 'QR_ONLY_UNRESOLVED','NO_ACCOUNT_LINK_OBSERVED','NO_OFFICIAL_URL','ACCESS_RESTRICTED',
 'FETCH_FAILED','PAUSED_BUDGET')),
 basis jsonb NOT NULL DEFAULT '{}', observed_links jsonb NOT NULL DEFAULT '[]',
 official_article_links jsonb NOT NULL DEFAULT '[]', raw_evidence_path text NOT NULL DEFAULT '',
 raw_evidence_hash text NOT NULL DEFAULT '', request_sent boolean NOT NULL DEFAULT false,
 observed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS identity_observation_member_idx ON source_identity_observations(member_id,observed_at);
CREATE INDEX IF NOT EXISTS identity_observation_scope_idx ON source_identity_observations(scope_version,state);
