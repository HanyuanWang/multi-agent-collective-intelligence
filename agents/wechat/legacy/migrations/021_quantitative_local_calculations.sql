-- Calculation reproducibility is a local review outcome, not factual/independent confirmation.
ALTER TABLE qv_local_reviews ADD COLUMN IF NOT EXISTS calculation jsonb NOT NULL DEFAULT '{}';
ALTER TABLE qv_local_reviews DROP CONSTRAINT IF EXISTS qv_local_reviews_decision_check;
ALTER TABLE qv_local_reviews ADD CONSTRAINT qv_local_reviews_decision_check CHECK(decision IN (
 'NON_FACTUAL_MEASUREMENT','INVALID_COMPOUND_EXTRACTION','METRIC_ROLE_CORRECTED','UNRESOLVED_NEEDS_PRIMARY','CALCULATION_REPRODUCED'));