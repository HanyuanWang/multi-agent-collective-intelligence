CREATE TABLE monitor_subscriptions (
 id text PRIMARY KEY, identity_key text UNIQUE NOT NULL, name text NOT NULL,
 provider text NOT NULL, source_id text REFERENCES source_registry(id), config jsonb NOT NULL,
 interval_seconds integer NOT NULL CHECK(interval_seconds>=60), enabled boolean NOT NULL DEFAULT true,
 next_due_at timestamptz NOT NULL DEFAULT now(), active_job_id text REFERENCES research_jobs(id),
 last_success_at timestamptz, last_error jsonb, coverage jsonb NOT NULL DEFAULT '{}',
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE monitor_runs (
 id text PRIMARY KEY REFERENCES research_jobs(id), monitor_id text NOT NULL REFERENCES monitor_subscriptions(id),
 status text NOT NULL DEFAULT 'queued', pages integer NOT NULL DEFAULT 0,
 metadata_seen integer NOT NULL DEFAULT 0, coverage jsonb NOT NULL DEFAULT '{}',
 started_at timestamptz, finished_at timestamptz, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE research_candidates (
 id text PRIMARY KEY, candidate_key text UNIQUE NOT NULL, kind text NOT NULL,
 canonical_url text NOT NULL, title text NOT NULL, metadata jsonb NOT NULL,
 current_metadata_version text, status text NOT NULL DEFAULT 'metadata_only',
 artifact_id text REFERENCES research_artifacts(id), first_seen_at timestamptz NOT NULL DEFAULT now(),
 last_seen_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE candidate_versions (
 id text PRIMARY KEY, candidate_id text NOT NULL REFERENCES research_candidates(id),
 version_label text NOT NULL, metadata_hash text NOT NULL, metadata jsonb NOT NULL,
 source_url text NOT NULL, disclosed_at text, discovered_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(candidate_id,version_label,metadata_hash)
);
CREATE TABLE candidate_observations (
 id text PRIMARY KEY, candidate_id text NOT NULL REFERENCES research_candidates(id),
 version_id text NOT NULL REFERENCES candidate_versions(id), monitor_id text REFERENCES monitor_subscriptions(id),
 job_id text NOT NULL REFERENCES research_jobs(id), source_url text NOT NULL,
 provenance jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(candidate_id,version_id,job_id,source_url)
);
CREATE INDEX candidate_search ON research_candidates USING gin(to_tsvector('simple',title || ' ' || metadata::text));
CREATE TABLE candidate_processing (
 version_id text NOT NULL REFERENCES candidate_versions(id), task_kind text NOT NULL,
 job_id text NOT NULL REFERENCES research_jobs(id), created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(version_id,task_kind)
);
CREATE TABLE monitor_snapshots (
 id text PRIMARY KEY, subject_key text NOT NULL, monitor_id text NOT NULL REFERENCES monitor_subscriptions(id),
 job_id text NOT NULL REFERENCES research_jobs(id), fingerprint text NOT NULL,
 data jsonb NOT NULL, source_url text NOT NULL, observed_at timestamptz NOT NULL DEFAULT now(),
 last_seen_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(subject_key,fingerprint)
);
CREATE INDEX monitor_snapshot_subject ON monitor_snapshots(subject_key,observed_at DESC);
CREATE TABLE monitor_change_events (
 id text PRIMARY KEY, event_key text UNIQUE NOT NULL, event_type text NOT NULL,
 subject_key text NOT NULL, candidate_id text REFERENCES research_candidates(id),
 snapshot_id text REFERENCES monitor_snapshots(id), monitor_id text REFERENCES monitor_subscriptions(id),
 job_id text REFERENCES research_jobs(id), source_url text NOT NULL, version text,
 evidence jsonb NOT NULL, payload jsonb NOT NULL,
 observed_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE research_entities (
 id text PRIMARY KEY, identity_key text UNIQUE NOT NULL, entity_type text NOT NULL,
 name text NOT NULL, identifiers jsonb NOT NULL DEFAULT '{}',
 identity_status text NOT NULL DEFAULT 'unverified', created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE research_entity_evidence (
 id text PRIMARY KEY, candidate_id text NOT NULL REFERENCES research_candidates(id),
 version_id text NOT NULL REFERENCES candidate_versions(id), entity_id text REFERENCES research_entities(id),
 relation_type text NOT NULL, status text NOT NULL, evidence jsonb NOT NULL,
 UNIQUE(version_id,entity_id,relation_type)
);
CREATE TABLE paper_code_links (
 id text PRIMARY KEY, paper_key text NOT NULL, repository_key text NOT NULL,
 status text NOT NULL, signals jsonb NOT NULL, evidence jsonb NOT NULL,
 job_id text REFERENCES research_jobs(id), created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(paper_key,repository_key)
);
CREATE TABLE service_runtime (
 id text PRIMARY KEY, pid integer, heartbeat timestamptz NOT NULL DEFAULT now(),
 details jsonb NOT NULL DEFAULT '{}'
);
