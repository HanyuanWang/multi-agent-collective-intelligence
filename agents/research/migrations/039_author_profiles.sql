-- Additive author product; no change to paper ingestion, topic indices or historical evidence.
CREATE TABLE author_facts (
 fact_id uuid PRIMARY KEY, author_id uuid NOT NULL REFERENCES author_profiles(author_id),
 kind text NOT NULL CHECK(kind IN ('affiliation','asset','company','external_publication','commercialization','priority')),
 identity_key text NOT NULL, value jsonb NOT NULL,
 verification_status text NOT NULL CHECK(verification_status IN ('verified','self_reported','needs_review')),
 evidence_id uuid NOT NULL REFERENCES author_evidence(evidence_id), updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(author_id,kind,identity_key)
);
CREATE INDEX author_facts_lookup ON author_facts(author_id,kind);
CREATE TABLE author_profile_snapshots (
 author_id uuid PRIMARY KEY REFERENCES author_profiles(author_id), document jsonb NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE author_refresh_queue (
 author_id uuid PRIMARY KEY REFERENCES author_profiles(author_id), revision bigint NOT NULL DEFAULT 1,
 status text NOT NULL DEFAULT 'pending', attempts integer NOT NULL DEFAULT 0,
 due_at timestamptz NOT NULL DEFAULT now(), lease_until timestamptz, last_error text,
 updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX author_refresh_due ON author_refresh_queue(status,due_at);
CREATE TABLE author_refresh_runs (
 run_id uuid PRIMARY KEY, author_id uuid REFERENCES author_profiles(author_id),
 status text NOT NULL, started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
 details jsonb NOT NULL DEFAULT '{}'
);
CREATE TABLE author_metrics (
 author_id uuid NOT NULL REFERENCES author_profiles(author_id), metric_name text NOT NULL,
 raw_value jsonb, normalized_score numeric CHECK(normalized_score BETWEEN 0 AND 100),
 scoring_method text NOT NULL, evidence_ids uuid[] NOT NULL DEFAULT '{}',
 confidence numeric NOT NULL CHECK(confidence BETWEEN 0 AND 1), missing_data_flag boolean NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(author_id,metric_name)
);
CREATE TABLE author_collaborations (
 author_id uuid NOT NULL REFERENCES author_profiles(author_id), collaborator_author_id uuid NOT NULL REFERENCES author_profiles(author_id),
 shared_papers integer NOT NULL, collaboration_years integer[] NOT NULL DEFAULT '{}',
 collaboration_strength numeric NOT NULL, supporting_paper_ids text[] NOT NULL,
 evidence_ids uuid[] NOT NULL DEFAULT '{}', active boolean NOT NULL DEFAULT true, updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(author_id,collaborator_author_id), CHECK(author_id<>collaborator_author_id)
);
CREATE OR REPLACE FUNCTION author_enqueue_refresh() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 INSERT INTO author_refresh_queue(author_id) VALUES(NEW.author_id)
 ON CONFLICT(author_id) DO UPDATE SET revision=author_refresh_queue.revision+1,status='pending',attempts=0,due_at=now(),updated_at=now();
 IF TG_TABLE_NAME='author_papers' THEN
   INSERT INTO author_refresh_queue(author_id) SELECT DISTINCT author_id FROM author_papers WHERE paper_id=NEW.paper_id AND author_id<>NEW.author_id
   ON CONFLICT(author_id) DO UPDATE SET revision=author_refresh_queue.revision+1,status='pending',attempts=0,due_at=now(),updated_at=now();
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER author_profiles_refresh AFTER INSERT OR UPDATE ON author_profiles FOR EACH ROW EXECUTE FUNCTION author_enqueue_refresh();
CREATE TRIGGER author_papers_refresh AFTER INSERT OR UPDATE ON author_papers FOR EACH ROW EXECUTE FUNCTION author_enqueue_refresh();
CREATE TRIGGER author_facts_refresh AFTER INSERT OR UPDATE ON author_facts FOR EACH ROW EXECUTE FUNCTION author_enqueue_refresh();
INSERT INTO author_refresh_queue(author_id) SELECT author_id FROM author_profiles ON CONFLICT DO NOTHING;
