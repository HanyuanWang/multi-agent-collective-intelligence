-- Extend complete derived PDF proof capacity; no truncation or access/permission changes.
-- Existing source bytes, receipt states and native parser limits remain unchanged.
ALTER TABLE qv_pdf_proofs DROP CONSTRAINT IF EXISTS qv_pdf_proofs_page_count_check;
ALTER TABLE qv_pdf_proofs ADD CONSTRAINT qv_pdf_proofs_page_count_check CHECK (page_count BETWEEN 1 AND 800);
