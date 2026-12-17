
CREATE TABLE IF NOT EXISTS daily_lead_runs(day date PRIMARY KEY,status text default 'queued',created_at timestamptz default now(),error text,budgets jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS daily_lead_tasks(id uuid PRIMARY KEY,day date REFERENCES daily_lead_runs,kind text,target text,status text default 'queued',attempts int default 0,lease_until timestamptz,started_at timestamptz,finished_at timestamptz,error text,metrics jsonb default '{}',UNIQUE(day,kind,target));
CREATE TABLE IF NOT EXISTS daily_lead_notes(day date REFERENCES daily_lead_runs,note_id text REFERENCES raw_notes,was_new boolean,PRIMARY KEY(day,note_id));
CREATE TABLE IF NOT EXISTS daily_lead_backlog(note_id text PRIMARY KEY REFERENCES raw_notes,discovered_day date REFERENCES daily_lead_runs,status text default 'deferred',priority int default 0,updated_at timestamptz default now());
CREATE TABLE IF NOT EXISTS startup_leads(note_id text PRIMARY KEY REFERENCES raw_notes,project_key text,display_name text,score int,classification text,source_label text,signals jsonb,score_reasons jsonb,evidence jsonb,updated_at timestamptz default now());
ALTER TABLE search_keywords ADD COLUMN IF NOT EXISTS daily_priority int default 50;
ALTER TABLE search_keywords ADD COLUMN IF NOT EXISTS daily_last_success timestamptz;
ALTER TABLE source_accounts ADD COLUMN IF NOT EXISTS daily_watch boolean default false;
ALTER TABLE source_accounts ADD COLUMN IF NOT EXISTS daily_last_success timestamptz;
ALTER TABLE source_accounts ADD COLUMN IF NOT EXISTS daily_new_notes int default 0;
ALTER TABLE startup_leads ADD COLUMN IF NOT EXISTS fields jsonb default '{}';
CREATE TABLE IF NOT EXISTS startup_project_mentions(mention_id uuid PRIMARY KEY,note_id text REFERENCES raw_notes,project_key text,project_name text,source_label text,evidence jsonb,fields jsonb,identity_status text default 'CANDIDATE_NAME',UNIQUE(note_id,project_key));
