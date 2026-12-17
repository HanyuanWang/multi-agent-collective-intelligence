BEGIN;
SET LOCAL search_path=xhs_venture;
CREATE TABLE IF NOT EXISTS candidate_field_evidence(
 id bigserial PRIMARY KEY,claim_id uuid NOT NULL REFERENCES structured_claims,note_id text NOT NULL REFERENCES raw_notes,
 field text NOT NULL,value text NOT NULL,evidence_id uuid NOT NULL REFERENCES evidence_records,
 char_start int NOT NULL,char_end int NOT NULL,basis text NOT NULL DEFAULT 'literal_unverified',
 UNIQUE(claim_id,field,value,evidence_id));
CREATE INDEX IF NOT EXISTS candidate_field_note_idx ON candidate_field_evidence(note_id);
INSERT INTO schema_migrations(name) VALUES('017_candidate_field_evidence') ON CONFLICT DO NOTHING;
COMMIT;
