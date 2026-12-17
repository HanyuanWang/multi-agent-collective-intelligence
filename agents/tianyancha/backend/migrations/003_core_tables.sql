-- 采集入库所需的核心表（001_schema.sql 从原库导出时漏掉了这六张）。
-- 采集 worker 会把「企业 -> 人员 -> 来源 -> 证据 -> 融资轮次 -> 参投方 -> 主赛道留档」整条链写进库，
-- 缺任何一张都会让入库事务报 UndefinedTable / InFailedSqlTransaction，界面上就表现为「采集失败、没有内容」。
-- 全部 IF NOT EXISTS：新用户空库建表，老用户增量补齐。

CREATE TABLE IF NOT EXISTS public.people (
    id text NOT NULL,
    name text NOT NULL,
    orcid text,
    affiliation text,
    education jsonb DEFAULT '[]'::jsonb NOT NULL,
    employment jsonb DEFAULT '[]'::jsonb NOT NULL,
    identity_status text DEFAULT 'unverified'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    CONSTRAINT people_pkey PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS public.sources (
    id text NOT NULL,
    url text NOT NULL,
    normalized_url text NOT NULL,
    title text NOT NULL,
    publisher text,
    published_at text,
    retrieved_at timestamp with time zone DEFAULT now() NOT NULL,
    provider text NOT NULL,
    content text DEFAULT ''::text NOT NULL,
    content_hash text NOT NULL,
    read_scope text NOT NULL,
    classification text NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT sources_pkey PRIMARY KEY (id)
);
CREATE UNIQUE INDEX IF NOT EXISTS sources_normalized_url_content_hash_key
    ON public.sources USING btree (normalized_url, content_hash);

CREATE TABLE IF NOT EXISTS public.evidence (
    id text NOT NULL,
    source_id text NOT NULL,
    entity_type text NOT NULL,
    entity_id text,
    field text NOT NULL,
    claim text NOT NULL,
    quote text NOT NULL,
    kind text NOT NULL,
    verification text DEFAULT 'source_reported'::text NOT NULL,
    conflicts_with text,
    created_at timestamp with time zone DEFAULT now(),
    CONSTRAINT evidence_pkey PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS evidence_entity_idx ON public.evidence USING btree (entity_type, entity_id, field);

CREATE TABLE IF NOT EXISTS public.funding_rounds (
    id text NOT NULL,
    company_id text NOT NULL,
    round text,
    announced_on text,
    disclosed_on text,
    amount text,
    currency text,
    amount_disclosed boolean,
    pre_money_valuation text,
    post_money_valuation text,
    valuation_currency text,
    valuation_basis text,
    investors jsonb DEFAULT '[]'::jsonb NOT NULL,
    investor_roles jsonb DEFAULT '[]'::jsonb NOT NULL,
    use_of_funds text,
    evidence_id text,
    verification text DEFAULT 'source_reported'::text NOT NULL,
    event_key text,
    date_basis text,
    period_precision text,
    original_statement text,
    superseded_by text,
    exclusion_reason text,
    created_at timestamp with time zone DEFAULT now(),
    CONSTRAINT funding_rounds_pkey PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS funding_rounds_company_idx ON public.funding_rounds USING btree (company_id);
CREATE INDEX IF NOT EXISTS funding_rounds_event_key_idx ON public.funding_rounds USING btree (event_key);

CREATE TABLE IF NOT EXISTS public.funding_participants (
    id text NOT NULL,
    funding_id text NOT NULL,
    institution text NOT NULL,
    role text DEFAULT 'participant'::text NOT NULL,
    source_id text,
    quote text,
    status text DEFAULT 'source_reported'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    CONSTRAINT funding_participants_pkey PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS funding_participants_funding_idx ON public.funding_participants USING btree (funding_id);

CREATE TABLE IF NOT EXISTS public.company_sector_classifications (
    id text NOT NULL,
    company_id text NOT NULL,
    taxonomy_version text NOT NULL,
    primary_sector text,
    sector_name text,
    parent_sector text,
    technology_tags jsonb DEFAULT '[]'::jsonb NOT NULL,
    classification_basis text,
    classification_evidence_url text,
    classification_status text DEFAULT 'PRIMARY_SECTOR_PENDING'::text NOT NULL,
    classified_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT company_sector_classifications_pkey PRIMARY KEY (id)
);
CREATE UNIQUE INDEX IF NOT EXISTS company_sector_classifications_company_version_key
    ON public.company_sector_classifications USING btree (company_id, taxonomy_version);
CREATE INDEX IF NOT EXISTS company_sector_classifications_sector_idx
    ON public.company_sector_classifications USING btree (primary_sector);

-- 外键单独加：老库里这些表可能已存在或已被删，用 DO 块兜住重复创建。
DO $$
BEGIN
    ALTER TABLE public.company_sector_classifications
        ADD CONSTRAINT company_sector_classifications_company_id_fkey
        FOREIGN KEY (company_id) REFERENCES public.companies(id) ON DELETE CASCADE;
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$
BEGIN
    ALTER TABLE public.funding_rounds
        ADD CONSTRAINT funding_rounds_company_id_fkey
        FOREIGN KEY (company_id) REFERENCES public.companies(id) ON DELETE CASCADE;
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$
BEGIN
    ALTER TABLE public.funding_rounds
        ADD CONSTRAINT funding_rounds_evidence_id_fkey
        FOREIGN KEY (evidence_id) REFERENCES public.evidence(id);
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$
BEGIN
    ALTER TABLE public.evidence
        ADD CONSTRAINT evidence_source_id_fkey
        FOREIGN KEY (source_id) REFERENCES public.sources(id);
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$
BEGIN
    ALTER TABLE public.funding_participants
        ADD CONSTRAINT funding_participants_funding_id_fkey
        FOREIGN KEY (funding_id) REFERENCES public.funding_rounds(id) ON DELETE CASCADE;
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;
