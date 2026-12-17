-- Preserve legacy queue statuses while giving pre-scope samples an honest
-- business-delivery state. A completed sample does not complete a 2-year scope.
UPDATE jobs SET business_state='PARTIAL'
 WHERE status='completed' AND business_state='RUNNING';
