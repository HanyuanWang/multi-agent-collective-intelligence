-- Broad metadata retrieval reads dates from a narrow cover, then hydrates selected-page evidence.
CREATE INDEX IF NOT EXISTS paper_search_dates_cover ON paper_index_state (candidate_id) INCLUDE (first_submitted_at,index_date,date_lower_bound,date_upper_bound,submission_date_status);
