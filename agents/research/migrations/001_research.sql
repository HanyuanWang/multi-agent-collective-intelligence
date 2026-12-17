CREATE TABLE source_registry (
 id text PRIMARY KEY, config jsonb NOT NULL, states jsonb NOT NULL,
 last_success_at timestamptz, last_failure jsonb, next_check_at timestamptz,
 updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE source_checks (
 id text PRIMARY KEY, source_id text REFERENCES source_registry(id), job_id text,
 checked_at timestamptz NOT NULL DEFAULT now(), status text NOT NULL, details jsonb NOT NULL
);
CREATE TABLE research_jobs (
 id text PRIMARY KEY, mode text NOT NULL CHECK(mode IN ('on_demand','backfill','continuous')),
 status text NOT NULL DEFAULT 'queued', stage text NOT NULL DEFAULT 'discovery',
 scope jsonb NOT NULL, budget jsonb NOT NULL, cursor jsonb NOT NULL DEFAULT '{}',
 checkpoint jsonb NOT NULL DEFAULT '{}', retry_count integer NOT NULL DEFAULT 0,
 interval_seconds integer, requested_action text, error jsonb,
 started_at timestamptz, heartbeat timestamptz, last_success_at timestamptz,
 next_run_at timestamptz NOT NULL DEFAULT now(),
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX research_jobs_queue ON research_jobs(status,next_run_at);
CREATE TABLE job_checkpoints (
 id bigserial PRIMARY KEY, job_id text NOT NULL REFERENCES research_jobs(id),
 stage text NOT NULL, checkpoint jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE job_events (
 id bigserial PRIMARY KEY, job_id text NOT NULL REFERENCES research_jobs(id),
 stage text NOT NULL, status text NOT NULL, message text NOT NULL,
 details jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE research_artifacts (
 id text PRIMARY KEY, artifact_key text UNIQUE NOT NULL, kind text NOT NULL,
 title text NOT NULL, source_url text NOT NULL, current_version text,
 metadata jsonb NOT NULL, last_checked_at timestamptz NOT NULL DEFAULT now(),
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE artifact_versions (
 id text PRIMARY KEY, artifact_id text NOT NULL REFERENCES research_artifacts(id),
 version text NOT NULL, raw_sha256 text NOT NULL, document jsonb NOT NULL,
 extraction jsonb NOT NULL, extractor_version text NOT NULL,
 fetched_at timestamptz NOT NULL DEFAULT now(), UNIQUE(artifact_id,version,raw_sha256,extractor_version)
);
CREATE TABLE evidence (
 id text PRIMARY KEY, artifact_id text NOT NULL REFERENCES research_artifacts(id),
 version_id text NOT NULL REFERENCES artifact_versions(id), source_url text NOT NULL,
 quote text NOT NULL, locator jsonb NOT NULL, claim_type text NOT NULL,
 verification_status text NOT NULL DEFAULT 'source_quote_matched',
 acquired_at timestamptz NOT NULL DEFAULT now(), disclosed_at text,
 extractor_version text NOT NULL
);
CREATE TABLE technical_findings (
 id text PRIMARY KEY, artifact_id text NOT NULL REFERENCES research_artifacts(id),
 version_id text NOT NULL REFERENCES artifact_versions(id), kind text NOT NULL,
 statement text NOT NULL, evidence_id text NOT NULL REFERENCES evidence(id)
);
CREATE TABLE experiment_results (
 id text PRIMARY KEY, artifact_id text NOT NULL REFERENCES research_artifacts(id),
 version_id text NOT NULL REFERENCES artifact_versions(id), data jsonb NOT NULL,
 evidence_id text REFERENCES evidence(id)
);
CREATE TABLE entity_relations (
 id text PRIMARY KEY, artifact_id text NOT NULL REFERENCES research_artifacts(id),
 version_id text NOT NULL REFERENCES artifact_versions(id), relation_type text NOT NULL,
 target text NOT NULL, status text NOT NULL, evidence_id text REFERENCES evidence(id),
 details jsonb NOT NULL DEFAULT '{}', UNIQUE(version_id,relation_type,target)
);
CREATE TABLE external_entity_mappings (
 id text PRIMARY KEY, entity_type text NOT NULL, local_id text NOT NULL,
 external_system text NOT NULL, external_id text NOT NULL, evidence_id text REFERENCES evidence(id),
 status text NOT NULL DEFAULT 'pending_review',
 UNIQUE(entity_type,external_system,external_id)
);
CREATE TABLE change_events (
 id text PRIMARY KEY, artifact_id text NOT NULL REFERENCES research_artifacts(id),
 version_id text NOT NULL REFERENCES artifact_versions(id), kind text NOT NULL,
 details jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE worker_health (
 id text PRIMARY KEY, heartbeat timestamptz NOT NULL DEFAULT now(),
 last_progress_at timestamptz, last_ingested_at timestamptz, details jsonb NOT NULL DEFAULT '{}'
);
