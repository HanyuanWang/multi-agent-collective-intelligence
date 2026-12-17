-- Read-only corpus views/pages: index only rejected keys and narrow deterministic page ordering.
CREATE INDEX IF NOT EXISTS corpus_state_rejected_keys_idx
 ON corpus_record_state(record_type,record_id)
 WHERE quality_status IN ('REMOVED','QUARANTINED');
CREATE INDEX IF NOT EXISTS corpus_archive_decision_idx ON corpus_record_archive(decision_id);
CREATE INDEX IF NOT EXISTS corpus_state_current_page_idx ON corpus_record_state
 ((CASE quality_status WHEN 'REMOVED' THEN 0 WHEN 'QUARANTINED' THEN 1 ELSE 2 END),updated_at DESC,record_type,record_id)
 INCLUDE(decision_id,quality_status);
CREATE INDEX IF NOT EXISTS corpus_state_type_page_idx ON corpus_record_state
 (record_type,(CASE quality_status WHEN 'REMOVED' THEN 0 WHEN 'QUARANTINED' THEN 1 ELSE 2 END),updated_at DESC,record_id)
 INCLUDE(decision_id,quality_status);
CREATE INDEX IF NOT EXISTS corpus_review_run_page_idx ON corpus_review_items
 (run_id,(CASE quality_status WHEN 'REMOVED' THEN 0 WHEN 'QUARANTINED' THEN 1 ELSE 2 END),record_type,record_id)
 INCLUDE(decision_id,quality_status);
ANALYZE corpus_record_state;
ANALYZE corpus_review_items;
ANALYZE corpus_record_archive;
ANALYZE corpus_active_evidence;
