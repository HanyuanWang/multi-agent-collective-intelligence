-- Denormalize dispatch scope only in mutable leases; evidence remains immutable.
ALTER TABLE preanalysis_task_state ADD COLUMN batch_id text REFERENCES preanalysis_batches(id);
UPDATE preanalysis_task_state s SET batch_id=i.batch_id FROM preanalysis_batch_items i WHERE i.id=s.item_id;
ALTER TABLE preanalysis_task_state ALTER COLUMN batch_id SET NOT NULL;
CREATE INDEX preanalysis_scoped_pending ON preanalysis_task_state(batch_id,item_id)
 WHERE state IN ('queued','retry_wait');
