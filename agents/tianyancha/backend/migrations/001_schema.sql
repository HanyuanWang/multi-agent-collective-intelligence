--
-- PostgreSQL database dump
--

-- Dumped from database version 18.6
-- Dumped by pg_dump version 18.6

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SET search_path = public;
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: companies; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.companies (
    id text NOT NULL,
    name text NOT NULL,
    legal_name text,
    website text,
    founded_on text,
    location text,
    industry text,
    technology_route text,
    product text,
    stage text DEFAULT '新发现'::text,
    commercialization text,
    registry_id text,
    details jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    sector_name text,
    parent_sector text,
    classification_basis text,
    classification_evidence_url text,
    classification_version text,
    classified_at timestamp with time zone,
    ai_relevance_status text,
    primary_sector text,
    sector_status text,
    technology_tags jsonb,
    sector_evidence jsonb
);

--
-- Name: company_people; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.company_people (
    company_id text NOT NULL,
    person_id text NOT NULL,
    role text NOT NULL,
    evidence_id text,
    identity_status text DEFAULT 'candidate'::text NOT NULL
);

--
-- Name: venture_financing_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.venture_financing_events (
    financing_event_id text NOT NULL,
    company_id text NOT NULL,
    legacy_funding_id text,
    company_name text NOT NULL,
    credit_code text,
    financing_date date,
    announcement_date date,
    financing_round text,
    financing_amount text,
    currency text,
    valuation jsonb,
    investors jsonb DEFAULT '[]'::jsonb NOT NULL,
    lead_investors jsonb DEFAULT '[]'::jsonb NOT NULL,
    evidence_status text DEFAULT 'provider_reported'::text NOT NULL,
    discovered_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT venture_financing_events_investors_check CHECK ((jsonb_typeof(investors) = 'array'::text)),
    CONSTRAINT venture_financing_events_lead_investors_check CHECK ((jsonb_typeof(lead_investors) = 'array'::text))
);

--
-- Name: company_aliases; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.company_aliases (
    id text NOT NULL,
    company_id text,
    alias text NOT NULL,
    normalized_alias text NOT NULL,
    kind text DEFAULT 'trade'::text NOT NULL,
    status text NOT NULL,
    source_id text,
    quote text NOT NULL,
    reason text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    CONSTRAINT company_aliases_status_check CHECK ((status = ANY (ARRAY['candidate'::text, 'source_reported'::text, 'confirmed'::text, 'rejected'::text])))
);

--
-- Name: sector_taxonomy_versions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.sector_taxonomy_versions (
    version text NOT NULL,
    name text NOT NULL,
    description text,
    taxonomy jsonb NOT NULL,
    effective_from timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

--
-- Name: venture_call_ledger; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.venture_call_ledger (
    id text NOT NULL,
    run_id text NOT NULL,
    company_id text,
    tool_name text NOT NULL,
    request_hash text NOT NULL,
    page_number integer,
    status text NOT NULL,
    reserved_cost numeric(14,4),
    actual_cost numeric(14,4),
    currency text,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    finished_at timestamp with time zone,
    error_code text
);

--
-- Name: venture_collection_jobs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.venture_collection_jobs (
    id text NOT NULL,
    kind text DEFAULT 'monthly'::text NOT NULL,
    window_start date,
    window_end date,
    status text DEFAULT 'queued'::text NOT NULL,
    trigger_kind text DEFAULT 'manual'::text NOT NULL,
    phase text,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    finished_at timestamp with time zone,
    progress jsonb DEFAULT '{}'::jsonb NOT NULL,
    log_tail text,
    out_dir text,
    stats jsonb DEFAULT '{}'::jsonb NOT NULL,
    error text,
    run_id text
);

--
-- Name: venture_company_checks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.venture_company_checks (
    company_id text NOT NULL,
    last_success_at timestamp with time zone,
    next_check_at timestamp with time zone,
    last_run_id text,
    provider_cursor jsonb,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

--
-- Name: venture_company_identifiers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.venture_company_identifiers (
    provider text NOT NULL,
    identifier_kind text NOT NULL,
    identifier_value text NOT NULL,
    company_id text NOT NULL,
    verified_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT venture_company_identifiers_identifier_kind_check CHECK ((identifier_kind = ANY (ARRAY['credit_code'::text, 'tianyancha_id'::text]))),
    CONSTRAINT venture_company_identifiers_identifier_value_check CHECK ((length(TRIM(BOTH FROM identifier_value)) > 0))
);

--
-- Name: venture_event_discovery_admissions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.venture_event_discovery_admissions (
    run_id text NOT NULL,
    source_provider text NOT NULL,
    source_record_id text NOT NULL,
    financing_event_id text NOT NULL,
    company_id text NOT NULL,
    event_snapshot jsonb NOT NULL,
    profile_snapshot jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

--
-- Name: venture_event_discovery_pages; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.venture_event_discovery_pages (
    id bigint NOT NULL,
    run_id text NOT NULL,
    page_number integer NOT NULL,
    request_cursor text,
    next_cursor text,
    raw jsonb NOT NULL,
    records jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

--
-- Name: venture_event_discovery_pages_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.venture_event_discovery_pages_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

--
-- Name: venture_event_discovery_pages_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.venture_event_discovery_pages_id_seq OWNED BY public.venture_event_discovery_pages.id;

--
-- Name: venture_event_discovery_runs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.venture_event_discovery_runs (
    id text NOT NULL,
    query jsonb NOT NULL,
    query_hash text NOT NULL,
    max_calls integer NOT NULL,
    reserved_calls integer DEFAULT 0 NOT NULL,
    cursor text,
    visited_cursors jsonb DEFAULT '[]'::jsonb NOT NULL,
    complete boolean DEFAULT false NOT NULL,
    status text DEFAULT 'queued'::text NOT NULL,
    error_code text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT venture_event_discovery_runs_max_calls_check CHECK ((max_calls > 0))
);

--
-- Name: venture_event_processing; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.venture_event_processing (
    run_id text NOT NULL,
    source_provider text NOT NULL,
    source_record_id text NOT NULL,
    input_hash text NOT NULL,
    status text NOT NULL,
    reason text,
    result jsonb DEFAULT '{}'::jsonb NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

--
-- Name: venture_event_sources; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.venture_event_sources (
    id text NOT NULL,
    financing_event_id text NOT NULL,
    source_provider text NOT NULL,
    source_record_id text NOT NULL,
    source_url text,
    source_id text,
    discovered_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

--
-- Name: venture_event_versions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.venture_event_versions (
    id bigint NOT NULL,
    financing_event_id text NOT NULL,
    source_reference text NOT NULL,
    payload_hash text NOT NULL,
    snapshot jsonb NOT NULL,
    observed_at timestamp with time zone DEFAULT now() NOT NULL
);

--
-- Name: venture_event_versions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.venture_event_versions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

--
-- Name: venture_event_versions_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.venture_event_versions_id_seq OWNED BY public.venture_event_versions.id;

--
-- Name: venture_run_items; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.venture_run_items (
    run_id text NOT NULL,
    company_id text NOT NULL,
    status text DEFAULT 'queued'::text NOT NULL,
    next_page integer DEFAULT 1 NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    error_code text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT venture_run_items_next_page_check CHECK ((next_page >= 1))
);

--
-- Name: venture_runs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.venture_runs (
    id text NOT NULL,
    status text DEFAULT 'queued'::text NOT NULL,
    filters jsonb NOT NULL,
    capabilities jsonb DEFAULT '{}'::jsonb NOT NULL,
    max_calls integer NOT NULL,
    reserved_calls integer DEFAULT 0 NOT NULL,
    max_cost numeric(14,4),
    reserved_cost numeric(14,4) DEFAULT 0 NOT NULL,
    currency text,
    stats jsonb DEFAULT '{}'::jsonb NOT NULL,
    error_code text,
    lease_owner text,
    lease_until timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT venture_runs_check CHECK ((reserved_calls <= max_calls)),
    CONSTRAINT venture_runs_check1 CHECK (((max_cost IS NULL) OR ((max_cost >= (0)::numeric) AND (reserved_cost <= max_cost)))),
    CONSTRAINT venture_runs_max_calls_check CHECK ((max_calls >= 0)),
    CONSTRAINT venture_runs_reserved_calls_check CHECK ((reserved_calls >= 0)),
    CONSTRAINT venture_runs_reserved_cost_check CHECK ((reserved_cost >= (0)::numeric)),
    CONSTRAINT venture_runs_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'awaiting_authorization'::text, 'budget_exhausted'::text, 'failed'::text, 'completed'::text, 'partial'::text])))
);

--
-- Name: venture_vc_agencies; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.venture_vc_agencies (
    idx integer NOT NULL,
    name text NOT NULL,
    grp text NOT NULL,
    aliases jsonb DEFAULT '[]'::jsonb NOT NULL,
    resolved_name text,
    last_status text,
    last_checked_at timestamp with time zone,
    note text,
    enabled boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    investor_id text,
    priority integer DEFAULT 100 NOT NULL,
    last_successful_checked_at timestamp with time zone,
    tianyancha_investor_identifier text
);

--
-- Name: venture_vc_weekly_runs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE IF NOT EXISTS public.venture_vc_weekly_runs (
    id text NOT NULL,
    window_start date NOT NULL,
    window_end date NOT NULL,
    executed_at timestamp with time zone DEFAULT now() NOT NULL,
    agencies_total integer DEFAULT 0 NOT NULL,
    agencies_matched integer DEFAULT 0 NOT NULL,
    records_fetched integer DEFAULT 0 NOT NULL,
    records_in_window integer DEFAULT 0 NOT NULL,
    ai_events integer DEFAULT 0 NOT NULL,
    ai_companies integer DEFAULT 0 NOT NULL,
    api_calls integer DEFAULT 0 NOT NULL,
    cost_note text,
    agency_coverage jsonb DEFAULT '[]'::jsonb NOT NULL,
    failures jsonb DEFAULT '[]'::jsonb NOT NULL,
    limitations jsonb DEFAULT '[]'::jsonb NOT NULL,
    event_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    window_days integer,
    trigger_kind text,
    job_id text
);

--
-- Name: venture_event_discovery_pages id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_discovery_pages ALTER COLUMN id SET DEFAULT nextval('public.venture_event_discovery_pages_id_seq'::regclass);

--
-- Name: venture_event_versions id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_versions ALTER COLUMN id SET DEFAULT nextval('public.venture_event_versions_id_seq'::regclass);

--
-- Name: companies companies_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.companies
    ADD CONSTRAINT companies_pkey PRIMARY KEY (id);

--
-- Name: companies companies_registry_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.companies
    ADD CONSTRAINT companies_registry_id_key UNIQUE (registry_id);

--
-- Name: company_aliases company_aliases_company_id_normalized_alias_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.company_aliases
    ADD CONSTRAINT company_aliases_company_id_normalized_alias_key UNIQUE (company_id, normalized_alias);

--
-- Name: company_aliases company_aliases_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.company_aliases
    ADD CONSTRAINT company_aliases_pkey PRIMARY KEY (id);

--
-- Name: company_people company_people_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.company_people
    ADD CONSTRAINT company_people_pkey PRIMARY KEY (company_id, person_id, role);

--
-- Name: sector_taxonomy_versions sector_taxonomy_versions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sector_taxonomy_versions
    ADD CONSTRAINT sector_taxonomy_versions_pkey PRIMARY KEY (version);

--
-- Name: venture_call_ledger venture_call_ledger_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_call_ledger
    ADD CONSTRAINT venture_call_ledger_pkey PRIMARY KEY (id);

--
-- Name: venture_collection_jobs venture_collection_jobs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_collection_jobs
    ADD CONSTRAINT venture_collection_jobs_pkey PRIMARY KEY (id);

--
-- Name: venture_company_checks venture_company_checks_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_company_checks
    ADD CONSTRAINT venture_company_checks_pkey PRIMARY KEY (company_id);

--
-- Name: venture_company_identifiers venture_company_identifiers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_company_identifiers
    ADD CONSTRAINT venture_company_identifiers_pkey PRIMARY KEY (provider, identifier_kind, identifier_value);

--
-- Name: venture_event_discovery_admissions venture_event_discovery_admissions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_discovery_admissions
    ADD CONSTRAINT venture_event_discovery_admissions_pkey PRIMARY KEY (run_id, source_provider, source_record_id);

--
-- Name: venture_event_discovery_pages venture_event_discovery_pages_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_discovery_pages
    ADD CONSTRAINT venture_event_discovery_pages_pkey PRIMARY KEY (id);

--
-- Name: venture_event_discovery_pages venture_event_discovery_pages_run_id_page_number_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_discovery_pages
    ADD CONSTRAINT venture_event_discovery_pages_run_id_page_number_key UNIQUE (run_id, page_number);

--
-- Name: venture_event_discovery_runs venture_event_discovery_runs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_discovery_runs
    ADD CONSTRAINT venture_event_discovery_runs_pkey PRIMARY KEY (id);

--
-- Name: venture_event_processing venture_event_processing_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_processing
    ADD CONSTRAINT venture_event_processing_pkey PRIMARY KEY (run_id, source_provider, source_record_id);

--
-- Name: venture_event_sources venture_event_sources_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_sources
    ADD CONSTRAINT venture_event_sources_pkey PRIMARY KEY (id);

--
-- Name: venture_event_sources venture_event_sources_source_provider_source_record_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_sources
    ADD CONSTRAINT venture_event_sources_source_provider_source_record_id_key UNIQUE (source_provider, source_record_id);

--
-- Name: venture_event_versions venture_event_versions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_versions
    ADD CONSTRAINT venture_event_versions_pkey PRIMARY KEY (id);

--
-- Name: venture_financing_events venture_financing_events_legacy_funding_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_financing_events
    ADD CONSTRAINT venture_financing_events_legacy_funding_id_key UNIQUE (legacy_funding_id);

--
-- Name: venture_financing_events venture_financing_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_financing_events
    ADD CONSTRAINT venture_financing_events_pkey PRIMARY KEY (financing_event_id);

--
-- Name: venture_run_items venture_run_items_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_run_items
    ADD CONSTRAINT venture_run_items_pkey PRIMARY KEY (run_id, company_id);

--
-- Name: venture_runs venture_runs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_runs
    ADD CONSTRAINT venture_runs_pkey PRIMARY KEY (id);

--
-- Name: venture_vc_agencies venture_vc_agencies_name_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_vc_agencies
    ADD CONSTRAINT venture_vc_agencies_name_key UNIQUE (name);

--
-- Name: venture_vc_agencies venture_vc_agencies_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_vc_agencies
    ADD CONSTRAINT venture_vc_agencies_pkey PRIMARY KEY (idx);

--
-- Name: venture_vc_weekly_runs venture_vc_weekly_runs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_vc_weekly_runs
    ADD CONSTRAINT venture_vc_weekly_runs_pkey PRIMARY KEY (id);

--
-- Name: companies_parent_sector_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX IF NOT EXISTS companies_parent_sector_idx ON public.companies USING btree (parent_sector);

--
-- Name: companies_primary_sector_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX IF NOT EXISTS companies_primary_sector_idx ON public.companies USING btree (primary_sector);

--
-- Name: company_alias_lookup; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX IF NOT EXISTS company_alias_lookup ON public.company_aliases USING btree (normalized_alias, status);

--
-- Name: company_name_search; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX IF NOT EXISTS company_name_search ON public.companies USING btree (lower(name));

--
-- Name: venture_collection_jobs_started_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX IF NOT EXISTS venture_collection_jobs_started_idx ON public.venture_collection_jobs USING btree (started_at DESC);

--
-- Name: venture_event_company_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX IF NOT EXISTS venture_event_company_date ON public.venture_financing_events USING btree (company_id, financing_date DESC);

--
-- Name: venture_vc_weekly_runs_executed_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX IF NOT EXISTS venture_vc_weekly_runs_executed_idx ON public.venture_vc_weekly_runs USING btree (executed_at DESC);

--
-- Name: company_aliases company_aliases_company_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.company_aliases
    ADD CONSTRAINT company_aliases_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.companies(id) ON DELETE SET NULL;

--
-- Name: company_aliases company_aliases_source_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

--
-- Name: company_people company_people_company_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.company_people
    ADD CONSTRAINT company_people_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.companies(id) ON DELETE CASCADE;

--
-- Name: company_people company_people_evidence_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

--
-- Name: company_people company_people_person_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

--
-- Name: venture_call_ledger venture_call_ledger_company_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_call_ledger
    ADD CONSTRAINT venture_call_ledger_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.companies(id);

--
-- Name: venture_call_ledger venture_call_ledger_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_call_ledger
    ADD CONSTRAINT venture_call_ledger_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.venture_runs(id);

--
-- Name: venture_company_checks venture_company_checks_company_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_company_checks
    ADD CONSTRAINT venture_company_checks_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.companies(id);

--
-- Name: venture_company_checks venture_company_checks_last_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_company_checks
    ADD CONSTRAINT venture_company_checks_last_run_id_fkey FOREIGN KEY (last_run_id) REFERENCES public.venture_runs(id);

--
-- Name: venture_company_identifiers venture_company_identifiers_company_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_company_identifiers
    ADD CONSTRAINT venture_company_identifiers_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.companies(id);

--
-- Name: venture_event_discovery_admissions venture_event_discovery_admissions_company_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_discovery_admissions
    ADD CONSTRAINT venture_event_discovery_admissions_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.companies(id);

--
-- Name: venture_event_discovery_admissions venture_event_discovery_admissions_financing_event_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_discovery_admissions
    ADD CONSTRAINT venture_event_discovery_admissions_financing_event_id_fkey FOREIGN KEY (financing_event_id) REFERENCES public.venture_financing_events(financing_event_id);

--
-- Name: venture_event_discovery_admissions venture_event_discovery_admissions_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_discovery_admissions
    ADD CONSTRAINT venture_event_discovery_admissions_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.venture_event_discovery_runs(id);

--
-- Name: venture_event_discovery_pages venture_event_discovery_pages_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_discovery_pages
    ADD CONSTRAINT venture_event_discovery_pages_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.venture_event_discovery_runs(id);

--
-- Name: venture_event_processing venture_event_processing_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_processing
    ADD CONSTRAINT venture_event_processing_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.venture_event_discovery_runs(id);

--
-- Name: venture_event_sources venture_event_sources_financing_event_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_sources
    ADD CONSTRAINT venture_event_sources_financing_event_id_fkey FOREIGN KEY (financing_event_id) REFERENCES public.venture_financing_events(financing_event_id);

--
-- Name: venture_event_sources venture_event_sources_source_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

--
-- Name: venture_event_versions venture_event_versions_financing_event_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_versions
    ADD CONSTRAINT venture_event_versions_financing_event_id_fkey FOREIGN KEY (financing_event_id) REFERENCES public.venture_financing_events(financing_event_id);

--
-- Name: venture_event_versions venture_event_versions_source_reference_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_event_versions
    ADD CONSTRAINT venture_event_versions_source_reference_fkey FOREIGN KEY (source_reference) REFERENCES public.venture_event_sources(id);

--
-- Name: venture_financing_events venture_financing_events_company_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_financing_events
    ADD CONSTRAINT venture_financing_events_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.companies(id);

--
-- Name: venture_financing_events venture_financing_events_legacy_funding_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

--
-- Name: venture_run_items venture_run_items_company_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_run_items
    ADD CONSTRAINT venture_run_items_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.companies(id);

--
-- Name: venture_run_items venture_run_items_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.venture_run_items
    ADD CONSTRAINT venture_run_items_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.venture_runs(id);

--
-- PostgreSQL database dump complete
--

