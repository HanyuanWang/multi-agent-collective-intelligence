
CREATE TABLE IF NOT EXISTS venture_resolution_actions(
 action_id uuid PRIMARY KEY,review_id uuid REFERENCES venture_project_reviews(review_id),project_id uuid REFERENCES venture_projects(project_id),
 kind text NOT NULL,old_value jsonb NOT NULL,new_value jsonb NOT NULL,source_ids jsonb NOT NULL,reason text NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS venture_entity_role_overrides(
 company_id uuid PRIMARY KEY REFERENCES companies(id),role text NOT NULL,source_id uuid NOT NULL REFERENCES verification_sources(id),
 quote text NOT NULL,reason text NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS venture_manual_field_checks(
 check_id uuid PRIMARY KEY,project_id uuid NOT NULL REFERENCES venture_projects(project_id),event_id uuid REFERENCES candidate_events(id),field_name text NOT NULL,
 claimed_value jsonb,observed_value jsonb NOT NULL,verdict text NOT NULL,source_id uuid NOT NULL REFERENCES verification_sources(id),
 source_quote text NOT NULL,source_start int NOT NULL,source_end int NOT NULL,query text NOT NULL,reason text NOT NULL,
 verification_scope text NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
