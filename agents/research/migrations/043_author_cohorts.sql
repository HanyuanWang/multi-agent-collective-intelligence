CREATE TABLE IF NOT EXISTS author_research_cohorts (
 cohort_key text PRIMARY KEY,document jsonb NOT NULL,updated_at timestamptz NOT NULL DEFAULT now()
);
