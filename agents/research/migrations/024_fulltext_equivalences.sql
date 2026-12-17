-- Preserve every original metadata task while sharing one exact arXiv version.
CREATE TABLE fulltext_content_parents (
 content_key text PRIMARY KEY,parent_task_id text NOT NULL UNIQUE REFERENCES pipeline_queue(id),
 candidate_key text NOT NULL,version_label text NOT NULL,original_task jsonb NOT NULL,
 artifact_id text REFERENCES research_artifacts(id),artifact_version_id text REFERENCES artifact_versions(id),
 verified_raw_sha256 text,verified_at timestamptz,created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE fulltext_content_equivalences (
 child_task_id text PRIMARY KEY REFERENCES pipeline_queue(id),
 parent_task_id text NOT NULL REFERENCES pipeline_queue(id),
 content_key text NOT NULL REFERENCES fulltext_content_parents(content_key),
 source_metadata_version_id text NOT NULL REFERENCES candidate_versions(id),
 original_task jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),
 released_at timestamptz,reuse_evidence jsonb,
 CHECK(child_task_id<>parent_task_id)
);
CREATE INDEX fulltext_equivalence_parent_pending ON fulltext_content_equivalences(parent_task_id,child_task_id) WHERE released_at IS NULL;
CREATE INDEX fulltext_equivalence_old_queue_scan ON pipeline_queue(created_at,id) WHERE role='fulltext' AND kind='acquire_candidate';
