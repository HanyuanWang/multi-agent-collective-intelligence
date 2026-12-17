CREATE TABLE IF NOT EXISTS external_review_batches (
 id text PRIMARY KEY, created_at timestamptz NOT NULL DEFAULT now(),
 scope text NOT NULL, status text NOT NULL DEFAULT 'REVIEWING',
 publication_hold boolean NOT NULL DEFAULT true
);
CREATE TABLE IF NOT EXISTS external_review_notes (
 batch_id text REFERENCES external_review_batches, note_id text REFERENCES raw_notes,
 body_hash text NOT NULL, status text NOT NULL DEFAULT 'PENDING',
 event_claims int NOT NULL DEFAULT 0, event_checks int NOT NULL DEFAULT 0,
 research_claims int NOT NULL DEFAULT 0, research_checks int NOT NULL DEFAULT 0,
 last_reviewed_at timestamptz, reason text,
 PRIMARY KEY(batch_id,note_id,body_hash)
);
CREATE TABLE IF NOT EXISTS pending_formal_promotions (
 id text PRIMARY KEY,batch_id text REFERENCES external_review_batches,
 note_id text REFERENCES raw_notes,kind text NOT NULL,entity_id text NOT NULL,
 proposed jsonb NOT NULL,status text NOT NULL DEFAULT 'HELD_FOR_BATCH_REVIEW',
 created_at timestamptz NOT NULL DEFAULT now()
);
