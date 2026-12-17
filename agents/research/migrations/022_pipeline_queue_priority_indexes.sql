-- Production installed online with CREATE INDEX CONCURRENTLY; catalog receipts retained.
-- Fresh databases create the same selective indexes transactionally.
CREATE INDEX IF NOT EXISTS pipeline_queue_priority_claim ON pipeline_queue (role,
   (CASE WHEN payload->>'force'='true' THEN 0
    WHEN payload->>'priority' IN ('user_requested','bulk_bootstrap') THEN 1 ELSE 2 END),
   next_run_at,created_at) WHERE state IN ('queued','retry_wait','budget_wait','waiting_children');
CREATE INDEX IF NOT EXISTS pipeline_normalization_partition_lookup ON pipeline_queue ((payload->>'partition_id'),state) WHERE role='normalization';
CREATE INDEX IF NOT EXISTS pipeline_normalization_page_lookup ON pipeline_queue ((payload->>'page_id'),state) WHERE role='normalization';
CREATE INDEX IF NOT EXISTS pipeline_normalization_job_lookup ON pipeline_queue ((payload->>'job_id'),state) WHERE role='normalization';
CREATE INDEX IF NOT EXISTS pipeline_bulk_snapshot_lookup ON pipeline_queue ((payload->>'snapshot_id'),kind,state) WHERE kind IN ('bulk_metadata_page','bulk_taxonomy_page');
