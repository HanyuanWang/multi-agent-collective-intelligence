-- Additive metadata observations and relation evidence. No old record rewrite.
CREATE TABLE topic_external_requests (
 id text PRIMARY KEY, job_id text NOT NULL, provider text NOT NULL,
 request_key text NOT NULL, source_url text NOT NULL, status text NOT NULL,
 http_status integer, reason text, retry_after integer, response_sha256 text,
 response jsonb NOT NULL DEFAULT '{}', checked_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX topic_external_cache ON topic_external_requests(request_key,checked_at DESC);
CREATE INDEX topic_external_job ON topic_external_requests(job_id,checked_at);
CREATE TABLE topic_external_observations (
 id text PRIMARY KEY, observation_key text UNIQUE NOT NULL, job_id text NOT NULL,
 candidate_id text REFERENCES research_candidates(id), provider text NOT NULL,
 source_id text NOT NULL, source_url text NOT NULL, identifiers jsonb NOT NULL,
 metadata jsonb NOT NULL, status text NOT NULL, checked_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX topic_external_identity ON topic_external_observations(provider,source_id);
CREATE INDEX topic_external_candidate ON topic_external_observations(candidate_id,checked_at DESC);
CREATE TABLE topic_paper_relations (
 id text PRIMARY KEY, relation_key text UNIQUE NOT NULL,
 candidate_id text NOT NULL REFERENCES research_candidates(id),
 relation_type text NOT NULL CHECK(relation_type IN ('reference','cited_by')),
 provider text NOT NULL, target_id text NOT NULL, target jsonb NOT NULL,
 source_url text NOT NULL, evidence jsonb NOT NULL, job_id text NOT NULL,
 checked_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX topic_paper_relation_lookup ON topic_paper_relations(candidate_id,relation_type,checked_at DESC);
