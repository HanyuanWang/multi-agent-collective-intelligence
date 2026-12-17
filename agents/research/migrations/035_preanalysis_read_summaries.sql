-- Read summaries live only beside mutable dispatch pointers. Immutable source,
-- analysis, eligibility and event records are not rewritten.
ALTER TABLE preanalysis_task_state
 ADD COLUMN qualification text NOT NULL DEFAULT 'unclassified',
 ADD COLUMN lane text NOT NULL DEFAULT 'unclassified',
 ADD COLUMN analysis_level text,
 ADD COLUMN display_label text,
 ADD COLUMN title text,
 ADD COLUMN canonical_url text,
 ADD COLUMN record_created_at timestamptz;

UPDATE preanalysis_task_state s SET
 qualification=COALESCE(i.eligibility->>'status','unclassified'),
 lane=COALESCE(i.eligibility->>'lane','unclassified')
 FROM preanalysis_batch_items i WHERE i.id=s.item_id;
UPDATE preanalysis_task_state s SET
 analysis_level=r.analysis->>'analysis_level',display_label=r.analysis->>'display_label',
 title=r.source_snapshot->>'title',canonical_url=r.source_snapshot->>'canonical_url',
 record_created_at=r.created_at
 FROM preanalysis_records r WHERE r.id=s.record_id;

CREATE FUNCTION preanalysis_refresh_read_summary() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='INSERT' OR NEW.item_id IS DISTINCT FROM OLD.item_id OR NEW.batch_id IS DISTINCT FROM OLD.batch_id THEN
  SELECT i.batch_id,COALESCE(i.eligibility->>'status','unclassified'),COALESCE(i.eligibility->>'lane','unclassified')
   INTO NEW.batch_id,NEW.qualification,NEW.lane FROM preanalysis_batch_items i WHERE i.id=NEW.item_id;
 ELSE
  NEW.qualification=OLD.qualification;NEW.lane=OLD.lane;
 END IF;
 IF TG_OP='INSERT' OR NEW.record_id IS DISTINCT FROM OLD.record_id THEN
  IF NEW.record_id IS NULL THEN
   NEW.analysis_level=NULL;NEW.display_label=NULL;NEW.title=NULL;
   NEW.canonical_url=NULL;NEW.record_created_at=NULL;
  ELSE
   SELECT r.analysis->>'analysis_level',r.analysis->>'display_label',
     r.source_snapshot->>'title',r.source_snapshot->>'canonical_url',r.created_at
    INTO NEW.analysis_level,NEW.display_label,NEW.title,NEW.canonical_url,NEW.record_created_at
    FROM preanalysis_records r WHERE r.id=NEW.record_id;
  END IF;
 ELSE
  NEW.analysis_level=OLD.analysis_level;NEW.display_label=OLD.display_label;
  NEW.title=OLD.title;NEW.canonical_url=OLD.canonical_url;NEW.record_created_at=OLD.record_created_at;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER preanalysis_read_summary_sync BEFORE INSERT OR UPDATE ON preanalysis_task_state
 FOR EACH ROW EXECUTE FUNCTION preanalysis_refresh_read_summary();
CREATE INDEX preanalysis_state_summary ON preanalysis_task_state(batch_id,state,qualification,lane,analysis_level);
CREATE INDEX preanalysis_current_page ON preanalysis_task_state(batch_id,record_created_at DESC,record_id DESC)
 INCLUDE(item_id,qualification,lane) WHERE state='completed';
ANALYZE preanalysis_task_state;
