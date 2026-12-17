CREATE INDEX pipeline_candidate_lookup_idx ON pipeline_queue ((payload->>'candidate_id'),state);
CREATE INDEX job_candidate_lookup_idx ON research_jobs ((scope->>'candidate_id'),status);
CREATE INDEX paper_code_lookup_idx ON paper_code_links(paper_key,status);
CREATE INDEX paper_target_date_idx ON paper_index_state(index_date,relevance);
