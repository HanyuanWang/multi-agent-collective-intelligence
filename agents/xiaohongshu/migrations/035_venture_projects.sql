CREATE TABLE IF NOT EXISTS venture_projects (
 project_id uuid PRIMARY KEY, company_id uuid REFERENCES companies(id), project_name text NOT NULL,
 project_type text NOT NULL DEFAULT 'unconfirmed_technical_project', identity_status text NOT NULL DEFAULT 'UNVERIFIED',
 discovered_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 merged_into uuid REFERENCES venture_projects(project_id), UNIQUE(company_id)
);
CREATE TABLE IF NOT EXISTS venture_project_links (
 project_id uuid NOT NULL REFERENCES venture_projects(project_id), event_id uuid NOT NULL REFERENCES candidate_events(id),
 note_id text NOT NULL REFERENCES raw_notes(note_id), evidence_id uuid REFERENCES evidence_records(id),
 match_basis text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(project_id,event_id)
);
CREATE TABLE IF NOT EXISTS venture_project_reviews (
 review_id uuid PRIMARY KEY, project_id uuid REFERENCES venture_projects(project_id), event_id uuid,
 reason text NOT NULL, details jsonb NOT NULL, status text NOT NULL DEFAULT 'PENDING', created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS venture_project_evidence (
 evidence_id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES venture_projects(project_id), event_id uuid,
 note_id text REFERENCES raw_notes(note_id), image_id uuid REFERENCES image_assets(image_id), image_index integer,
 evidence_type text NOT NULL, field_name text NOT NULL, claimed_value jsonb, original_quote text,
 original_locator jsonb NOT NULL DEFAULT '{}', verdict text NOT NULL, external_evidence jsonb NOT NULL DEFAULT '[]',
 review_result_id uuid REFERENCES corpus_review_results(id), review_reason text, source_key text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), UNIQUE(project_id,source_key)
);
CREATE TABLE IF NOT EXISTS venture_project_jobs (
 job_id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES venture_projects(project_id), input_hash text NOT NULL,
 stage text NOT NULL DEFAULT 'VERIFY', status text NOT NULL DEFAULT 'QUEUED', attempts integer NOT NULL DEFAULT 0,
 next_run timestamptz NOT NULL DEFAULT now(), lease_until timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
 finished_at timestamptz, result jsonb NOT NULL DEFAULT '{}', error text, UNIQUE(project_id,input_hash,stage)
);
CREATE TABLE IF NOT EXISTS venture_project_runs (
 run_id uuid PRIMARY KEY, started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
 status text NOT NULL, metrics jsonb NOT NULL DEFAULT '{}', error text
);
CREATE INDEX IF NOT EXISTS venture_project_links_note_idx ON venture_project_links(note_id);
CREATE INDEX IF NOT EXISTS venture_project_evidence_project_idx ON venture_project_evidence(project_id);
CREATE TABLE IF NOT EXISTS venture_project_merge_audit (
 id uuid PRIMARY KEY, source_project_id uuid NOT NULL REFERENCES venture_projects(project_id),
 target_project_id uuid NOT NULL REFERENCES venture_projects(project_id), identity_key text NOT NULL,
 evidence_ids jsonb NOT NULL, old_values jsonb NOT NULL, reason text NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS venture_project_state_history (
 id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES venture_projects(project_id),
 old_value text NOT NULL,new_value text NOT NULL,evidence_ids jsonb NOT NULL,
 reason text NOT NULL,created_at timestamptz NOT NULL DEFAULT now()
);
