CREATE TABLE IF NOT EXISTS rq_verification_backlog(
 id text PRIMARY KEY,research_id text NOT NULL UNIQUE REFERENCES rq_claims(research_id),
 priority text NOT NULL,status text NOT NULL DEFAULT 'NEEDS_OPERATOR_SOURCE',reason text NOT NULL,
 attempts integer NOT NULL DEFAULT 0,max_attempts integer NOT NULL DEFAULT 3 CHECK(max_attempts BETWEEN 1 AND 5),
 available_at timestamptz,checkpoint jsonb NOT NULL DEFAULT '{}',last_case_id text REFERENCES rq_cases(id),
 created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS rq_backlog_ready_idx ON rq_verification_backlog(status,priority,available_at);
