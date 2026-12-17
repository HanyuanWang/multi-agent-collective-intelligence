CREATE OR REPLACE FUNCTION xhs_venture.hold_new_research_facts() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE current_batch text; source_note text;
BEGIN
 SELECT id INTO current_batch FROM xhs_venture.external_review_batches
 WHERE publication_hold AND status='REVIEWING' ORDER BY created_at DESC LIMIT 1;
 IF current_batch IS NULL THEN RETURN NEW; END IF;
 SELECT note_id INTO source_note FROM xhs_venture.research_claims WHERE id=NEW.claim_id;
 IF source_note IS NULL OR NOT EXISTS(SELECT 1 FROM xhs_venture.verification_sources WHERE id=NEW.source_id)
 THEN RAISE EXCEPTION 'Valid original claim and source required'; END IF;
 INSERT INTO xhs_venture.pending_formal_promotions(id,batch_id,note_id,kind,entity_id,proposed)
 VALUES('research:'||NEW.id||':'||md5(to_jsonb(NEW)::text),current_batch,source_note,'research_fact',NEW.id,to_jsonb(NEW))
 ON CONFLICT DO NOTHING;
 RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS hold_new_research_facts ON xhs_venture.research_facts;
CREATE TRIGGER hold_new_research_facts BEFORE INSERT OR UPDATE ON xhs_venture.research_facts
FOR EACH ROW EXECUTE FUNCTION xhs_venture.hold_new_research_facts();
