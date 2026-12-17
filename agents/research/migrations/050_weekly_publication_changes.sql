-- Change-driven publication projection; no historical corpus scan.
CREATE TABLE weekly_scholar_publication_changes (
 paper_id text PRIMARY KEY REFERENCES research_candidates(id) ON DELETE CASCADE,
 revision bigint NOT NULL DEFAULT 1,
 state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','indexed','excluded','failed')),
 attempts integer NOT NULL DEFAULT 0,
 reason text,
 queued_at timestamptz NOT NULL DEFAULT now(),
 processed_at timestamptz
);
CREATE INDEX weekly_publication_changes_pending ON weekly_scholar_publication_changes(queued_at,paper_id) WHERE state='pending';
CREATE FUNCTION weekly_enqueue_publication_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='UPDATE' THEN
  IF NEW.metadata IS NOT DISTINCT FROM OLD.metadata AND NEW.current_metadata_version IS NOT DISTINCT FROM OLD.current_metadata_version THEN
   RETURN NEW;
  END IF;
 END IF;
 IF NEW.metadata->>'metadata_source' IN ('pmlr','acl_anthology') OR
    EXISTS(SELECT 1 FROM weekly_scholar_publications WHERE paper_id=NEW.id) THEN
  INSERT INTO weekly_scholar_publication_changes(paper_id) VALUES(NEW.id)
  ON CONFLICT(paper_id) DO UPDATE SET revision=weekly_scholar_publication_changes.revision+1,
   state='pending',attempts=0,reason=NULL,queued_at=now(),processed_at=NULL;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER weekly_publication_changed AFTER INSERT OR UPDATE OF metadata,current_metadata_version
 ON research_candidates FOR EACH ROW EXECUTE FUNCTION weekly_enqueue_publication_change();
