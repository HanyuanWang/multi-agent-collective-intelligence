CREATE TABLE paper_code_assessments (
 id text PRIMARY KEY, link_id text NOT NULL REFERENCES paper_code_links(id),
 status text NOT NULL, signals jsonb NOT NULL, evidence jsonb NOT NULL,
 assessment_hash text NOT NULL, job_id text REFERENCES research_jobs(id),
 created_at timestamptz NOT NULL DEFAULT now(), UNIQUE(link_id,assessment_hash)
);
INSERT INTO paper_code_assessments(id,link_id,status,signals,evidence,assessment_hash,job_id)
SELECT md5(id || ':original'),id,status,signals,evidence,md5(status || signals::text || evidence::text),job_id
FROM paper_code_links;
