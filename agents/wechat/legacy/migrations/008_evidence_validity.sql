-- Keep previous evidence assertions and decisions; exclude retracted assertions
-- from current verdicts after deterministic rule revalidation.
ALTER TABLE verification_evidence ADD COLUMN IF NOT EXISTS validity_status text NOT NULL DEFAULT 'UNREVIEWED';
ALTER TABLE verification_evidence ADD COLUMN IF NOT EXISTS validated_by text NOT NULL DEFAULT '';
ALTER TABLE verification_evidence ADD COLUMN IF NOT EXISTS validated_at timestamptz;
ALTER TABLE verification_evidence ADD COLUMN IF NOT EXISTS invalid_reason text NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS verification_evidence_validity_idx ON verification_evidence(claim_id,validity_status);
