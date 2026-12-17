-- An independent submission-date reference, never a local-count denominator.
CREATE TABLE submission_census_scopes (
 id text PRIMARY KEY,campaign_id text NOT NULL REFERENCES historical_campaigns(id),
 root_id text NOT NULL REFERENCES submission_census_scopes(id),parent_id text REFERENCES submission_census_scopes(id),
 identity_key text UNIQUE NOT NULL,category text NOT NULL,start_date date NOT NULL,end_date date NOT NULL,
 state text NOT NULL DEFAULT 'queued',generation integer NOT NULL DEFAULT 1,
 cursor jsonb NOT NULL DEFAULT '{}',source_total bigint,source_ids jsonb NOT NULL DEFAULT '[]',
 missing_ids jsonb NOT NULL DEFAULT '[]',pending_normalization_ids jsonb NOT NULL DEFAULT '[]',
 source_complete boolean NOT NULL DEFAULT false,page_count integer NOT NULL DEFAULT 0,
 error jsonb,first_checked_at timestamptz,last_checked_at timestamptz,verified_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now(),
 CHECK(start_date<=end_date)
);
CREATE INDEX submission_census_campaign ON submission_census_scopes(campaign_id,parent_id,category,start_date);
CREATE TABLE submission_census_pages (
 id text PRIMARY KEY,scope_id text NOT NULL REFERENCES submission_census_scopes(id),generation integer NOT NULL,
 page_key text NOT NULL,request_cursor jsonb NOT NULL,next_cursor jsonb NOT NULL,
 source_total bigint,source_ids jsonb NOT NULL,raw_sha256 text NOT NULL,raw_path text NOT NULL,
 source_url text NOT NULL,coverage jsonb NOT NULL,unparsed jsonb NOT NULL,
 exhausted boolean NOT NULL,checked_at timestamptz,created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(scope_id,generation,page_key)
);
CREATE INDEX submission_census_page_scope ON submission_census_pages(scope_id,generation);
