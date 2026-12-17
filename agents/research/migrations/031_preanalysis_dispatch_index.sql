-- Keep each resumed claim proportional to the remaining queue, not all past items.
CREATE INDEX preanalysis_pending_dispatch ON preanalysis_task_state(item_id)
 INCLUDE(next_run_at) WHERE state IN ('queued','retry_wait');
