"""Evidence-backed organization retrieval and historical-title search.

Search matches are retrieval aids, never company IP, authorship, or experiment
verification. Aliases and paper relations retain their own source claims and do
not rewrite the publisher/arXiv metadata or the original submission date.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import date
from urllib.parse import urlsplit

from psycopg.types.json import Jsonb
from . import store

VERSION='evidence-search-20261105.2'
CANONICAL_MATCHES=''', matches AS (
 SELECT COALESCE(pwa.canonical_candidate_id,ca.canonical_candidate_id,r.id) AS id,
   max(r.rank) AS search_rank,array_agg(DISTINCT r.channel) AS search_match_channels
 FROM raw_matches r LEFT JOIN paper_work_aliases pwa ON pwa.alias_candidate_id=r.id AND pwa.status='resolved'
 LEFT JOIN candidate_aliases ca ON ca.alias_candidate_id=r.id AND ca.status='resolved'
 GROUP BY 1
)'''


def normalized(value):
    return re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',str(value)).casefold())


def _url(value):
    parts=urlsplit(value or '')
    if parts.scheme!='https' or not parts.hostname or parts.username or parts.password:
        raise ValueError('Evidence requires an explicit public HTTPS source URL')
    return parts


def _proof(evidence):
    value=dict(evidence)
    _url(value.get('source_url'))
    if not isinstance(value.get('quote'),str) or not value['quote'].strip():
        raise ValueError('A source quote is required; a name or URL alone is not evidence')
    if not any(value.get(k) for k in ('source_version','raw_sha256','fetched_at','checked_at')):
        raise ValueError('Retain source version, raw digest, or actual retrieval time')
    value['rule_version']=VERSION
    value['claim_boundary']='Source-reported organization identity or explicit research link; not platform-verified company IP or independent reproduction'
    return value


def register_organization(identity_key,name,website,alias_claims,conn=None):
    """Append evidenced names to an explicit organization identity.

    alias_claims: [{name, evidence:{source_url,quote,source_version/raw_sha256/
    fetched_at/checked_at,...}}]. Every name must occur in its supplied quote.
    The caller must acquire/inspect the cited source; this function does not turn
    an unverified raw path into a successful network acquisition.
    """
    if conn is None:
        with store.connection() as owned:
            return register_organization(identity_key,name,website,alias_claims,owned)
    _url(website)
    claims=[]
    for entry in alias_claims:
        alias=str(entry.get('name','')).strip();proof=_proof(entry['evidence'])
        if not normalized(alias) or normalized(alias) not in normalized(proof['quote']):
            raise ValueError('Organization alias must occur in the cited source quote')
        claim={'name':alias,'normalized_name':normalized(alias),'evidence':proof}
        claim['claim_key']=hashlib.sha256(json.dumps(claim,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        claims.append(claim)
    if not any(normalized(c['name'])==normalized(name) for c in claims):
        raise ValueError('Canonical organization name must also have source evidence')
    conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',('search-organization:'+identity_key,))
    prior=conn.execute('SELECT * FROM research_entities WHERE identity_key=%s FOR UPDATE',(identity_key,)).fetchone()
    if prior and prior['entity_type']!='organization':
        raise ValueError('An existing person or other entity cannot become an organization')
    if prior and prior['identifiers'].get('official_website') and urlsplit(prior['identifiers']['official_website']).hostname!=urlsplit(website).hostname:
        raise ValueError('A different official domain requires explicit identity review')
    identifiers=dict(prior['identifiers']) if prior else {}
    existing={c['claim_key']:c for c in identifiers.get('search_alias_claims',[])}
    existing.update({c['claim_key']:c for c in claims})
    identifiers.update(official_website=website,search_alias_claims=list(existing.values()),search_rule_version=VERSION)
    row=conn.execute('''INSERT INTO research_entities(id,identity_key,entity_type,name,identifiers,identity_status)
        VALUES(%s,%s,'organization',%s,%s,'source_reported') ON CONFLICT(identity_key)
        DO UPDATE SET identifiers=excluded.identifiers RETURNING *''',
        (store.identifier(),identity_key,name,Jsonb(identifiers))).fetchone()
    return row


def register_paper_reference(entity_id,candidate_id,evidence,relation_type='official_research_listing',
                             project_aliases=(),version_id=None,conn=None):
    """Attach a paper to an explicit source listing or paper affiliation.

    Official listings require the organization's registered domain and an exact
    paper target URL. Paper affiliations require the paper's own arXiv URL.
    This never links an earlier founder paper based on a matching author name.
    """
    if conn is None:
        with store.connection() as owned:
            return register_paper_reference(entity_id,candidate_id,evidence,relation_type,project_aliases,version_id,owned)
    from .paper_dedup import normalize_arxiv
    proof=_proof(evidence)
    org=conn.execute("SELECT * FROM research_entities WHERE id=%s AND entity_type='organization'",(entity_id,)).fetchone()
    paper=conn.execute("SELECT * FROM research_candidates WHERE id=%s AND kind IN ('paper','research_output','official_page','repository','model_or_dataset')",(candidate_id,)).fetchone()
    if not org or not paper:raise ValueError('Explicit organization and existing paper are required')
    vid=version_id or paper['current_metadata_version']
    version=conn.execute('SELECT id FROM candidate_versions WHERE id=%s AND candidate_id=%s',(vid,candidate_id)).fetchone()
    if not version:raise ValueError('Paper metadata version must belong to the selected paper')
    canonical=normalize_arxiv(paper['candidate_key']) or normalize_arxiv(paper['canonical_url'])
    source=_url(proof['source_url'])
    if relation_type=='official_research_listing':
        official=urlsplit(org['identifiers'].get('official_website','')).hostname
        if source.hostname!=official:raise ValueError('Official listing must use the explicitly registered organization domain')
        target=proof.get('target_url','')
        same_arxiv=bool(canonical and normalize_arxiv(target)==canonical)
        if not same_arxiv and target.rstrip('/')!=paper['canonical_url'].rstrip('/'):
            raise ValueError('Official listing must point to this exact paper, not a similar title')
    elif relation_type=='paper_affiliation':
        if not canonical or normalize_arxiv(proof['source_url'])!=canonical:
            raise ValueError('Affiliation evidence must identify this exact paper')
        names=[org['name']]+[c['name'] for c in org['identifiers'].get('search_alias_claims',[])]
        if not any(normalized(n) in normalized(proof['quote']) for n in names):
            raise ValueError('Affiliation quote must explicitly name the organization')
    else:raise ValueError('Unsupported organization-paper relation; title/author similarity is insufficient')
    for alias in project_aliases:
        def occurs(quote):
            if len(normalized(alias))<=5:
                return bool(re.search(r'(?<!\w)'+re.escape(alias)+r'(?!\w)',quote,re.I))
            return normalized(alias) in normalized(quote)
        supported=bool(normalized(alias)) and occurs(proof['quote'])
        if not supported:
            for alias_proof in proof.get('project_alias_evidence',[]):
                if alias_proof.get('alias')!=alias:continue
                checked=_proof(alias_proof)
                if checked['source_url']==proof['source_url'] and checked.get('raw_sha256') and checked.get('raw_sha256')==proof.get('raw_sha256') and occurs(checked['quote']):
                    supported=True;break
        if not supported:
            raise ValueError('Project alias must occur in the cited paper/listing quote')
    proof.update(project_aliases=list(project_aliases),entity_name=org['name'],metadata_version_id=vid)
    # Source revisions are append-only observations inside the existing relation;
    # the selected metadata version remains immutable.
    prior=conn.execute('''SELECT * FROM research_entity_evidence WHERE version_id=%s AND entity_id=%s
                          AND relation_type=%s FOR UPDATE''',(vid,entity_id,relation_type)).fetchone()
    old=prior['evidence'] if prior else {}
    observations=list(old.get('source_observations',[]))
    if old and not observations:observations=[old]
    fingerprint=lambda item:json.dumps(item,ensure_ascii=False,sort_keys=True,default=str)
    if fingerprint(proof) not in {fingerprint(item) for item in observations}:observations.append(proof)
    accumulated_aliases=list(dict.fromkeys(alias for observation in observations for alias in observation.get('project_aliases',[])))
    aggregate=dict(proof,source_observations=observations,project_aliases=accumulated_aliases)
    return conn.execute('''INSERT INTO research_entity_evidence(id,candidate_id,version_id,entity_id,relation_type,status,evidence)
        VALUES(%s,%s,%s,%s,%s,'source_reported_explicit',%s) ON CONFLICT(version_id,entity_id,relation_type)
        DO UPDATE SET evidence=excluded.evidence RETURNING *''',
        (store.identifier(),candidate_id,vid,entity_id,relation_type,Jsonb(aggregate))).fetchone()


def organization_matches(query,conn):
    key=normalized(query)
    if not key:return []
    rows=conn.execute("""SELECT id,name,identifiers,identity_status FROM research_entities
        WHERE entity_type='organization' AND identifiers ? 'search_alias_claims'
          AND identity_status NOT IN ('rejected','disputed','invalidated')""").fetchall()
    result=[]
    for row in rows:
        matches=[claim for claim in row['identifiers']['search_alias_claims'] if claim.get('normalized_name')==key]
        if matches:result.append(dict(entity_id=row['id'],name=row['name'],identity_status=row['identity_status'],aliases=matches))
    return result


def _like(query):
    return '%'+query.replace('!','!!').replace('%','!%').replace('_','!_')+'%'


# Translation is an explicit retrieval aid. It never assigns paper topics or
# organizations, and the original query and every expansion remain visible.
TOPIC_TERMS={
    '检索增强生成':'retrieval augmented generation','大语言模型':'large language model',
    '大模型':'large language model','强化学习':'reinforcement learning',
    '具身智能':'embodied','多模态':'multimodal','智能体':'agent',
    '世界模型':'world model','代码生成':'code generation','时间序列':'time series',
    '机器人':'robot','深度学习':'deep learning','机器学习':'machine learning',
    '扩散模型':'diffusion','推理':'reasoning','金融':'finance',
}


def query_expansions(query):
    translated=query
    changed=False
    for original,english in TOPIC_TERMS.items():
        if original in translated:changed=True
        translated=translated.replace(original,' '+english+' ')
    translated=' '.join(translated.split())
    return [translated] if changed and translated!=query and translated.strip() else []


def _short_word(query):
    return bool(re.fullmatch(r'[A-Za-z]{1,4}|[A-Z]{5,8}',query))


def _alias_predicate(query):
    if _short_word(query):
        return "p ~* %s OR regexp_replace(lower(p),'[^[:alnum:]]','','g') = %s",[r'\m'+re.escape(query)+r'\M',normalized(query)]
    return "p ILIKE %s ESCAPE '!' OR regexp_replace(lower(p),'[^[:alnum:]]','','g') LIKE %s ESCAPE '!'",[_like(query),_like(normalized(query)) if normalized(query) else None]


def _raw_matches(query,field,org_ids):
    """All large-table predicates have matching indexes; no short LIKE scans."""
    from .paper_dedup import normalize_arxiv,normalize_doi
    arxiv=normalize_arxiv(query);doi=normalize_doi(query)
    expansions=query_expansions(query) if field in ('all','title') else []
    parts=[];args=[];prefilters=[];prefilter_args=[]
    def add(sql,values=()):parts.append(sql);args.extend(values)
    if org_ids and field=='all':
        add("""SELECT r.candidate_id AS id,90 AS rank,'organization_alias' AS channel
          FROM research_entity_evidence r WHERE r.entity_id=ANY(%s::text[])
          AND r.status NOT IN ('rejected','disputed','invalidated')""",[org_ids])
    elif (field in ('all','identifier') and (arxiv or doi)) or field=='identifier':
        if arxiv:
            add("SELECT id,120 AS rank,'identifier' AS channel FROM research_candidates WHERE candidate_key=%s",['arxiv:'+arxiv])
        value=arxiv or doi or query
        identifier_type='arxiv' if arxiv else ('doi' if doi else None)
        add("""SELECT candidate_id AS id,120 AS rank,'identifier' AS channel FROM paper_identifier_claims
          WHERE identifier_value=%s AND (%s::text IS NULL OR identifier_type=%s)""",[value,identifier_type,identifier_type])
        if doi:
            add("""SELECT id,120 AS rank,'identifier' AS channel FROM research_candidates
              WHERE lower(COALESCE(metadata->>'doi',metadata->>'DOI'))=%s""",[doi])
        if not arxiv and not doi:
            add("SELECT id,120 AS rank,'identifier' AS channel FROM research_candidates WHERE candidate_key=%s",[query])
            if query.startswith(('https://','http://')):
                add("""SELECT id,120 AS rank,'source_url' AS channel FROM research_candidates
                  WHERE lower(rtrim(canonical_url,'/'))=%s""",[query.rstrip('/').lower()])
            elif re.search(r'[a-zA-Z0-9]{3}',query):
                add("SELECT id,60 AS rank,'source_url' AS channel FROM research_candidates WHERE canonical_url ILIKE %s ESCAPE '!'",[_like(query)])
    else:
        pattern=_like(query);key=normalized(query);npattern=_like(key) if key else None
        short_word=_short_word(query);word_pattern=r'\m'+re.escape(query)+r'\M'
        # A trgm LIKE with no extractable trigram degenerates to a full index
        # scan. In particular Chinese topic names and AI/RL must use indexed
        # tsqueries, not a regexp over every historical metadata version.
        syntax_query=bool('"' in query or re.search(r'(?<!\w)OR(?!\w)|(?<!\w)-\w',query))
        substring=bool(re.search(r'[a-zA-Z0-9]{3}',query)) and not syntax_query
        if field in ('all','title'):
            if substring and not short_word:
                # Materialize only small title text, not source metadata, once
                # for both literal and punctuation-normalized match channels.
                prefilters.extend([
                  "current_title_hits AS MATERIALIZED (SELECT id,title FROM research_candidates WHERE title ILIKE %s ESCAPE '!' OR regexp_replace(lower(title),'[^[:alnum:]]','','g') LIKE %s ESCAPE '!')",
                  "previous_title_hits AS MATERIALIZED (SELECT candidate_id,metadata->>'title' AS title FROM candidate_versions WHERE metadata->>'title' ILIKE %s ESCAPE '!' OR regexp_replace(lower(metadata->>'title'),'[^[:alnum:]]','','g') LIKE %s ESCAPE '!')"
                ])
                prefilter_args.extend([pattern,npattern,pattern,npattern])
                add("SELECT id,CASE WHEN lower(title)=lower(%s) THEN 100 ELSE 80 END,'current_title' FROM current_title_hits WHERE title ILIKE %s ESCAPE '!'",[query,pattern])
                add("SELECT id,75,'normalized_title' FROM current_title_hits WHERE regexp_replace(lower(title),'[^[:alnum:]]','','g') LIKE %s ESCAPE '!'",[npattern])
                add("SELECT candidate_id,70,'previous_title' FROM previous_title_hits WHERE title ILIKE %s ESCAPE '!'",[pattern])
                add("SELECT candidate_id,70,'previous_title' FROM previous_title_hits WHERE regexp_replace(lower(title),'[^[:alnum:]]','','g') LIKE %s ESCAPE '!'",[npattern])
            elif substring:
                add("SELECT c.id,CASE WHEN lower(c.title)=lower(%s) THEN 100 ELSE 80 END,'current_title' FROM research_candidates c WHERE c.title ~* %s",[query,word_pattern])
                add("SELECT v.candidate_id,70,'previous_title' FROM candidate_versions v WHERE v.metadata->>'title' ~* %s",[word_pattern])
            # websearch syntax supports nonadjacent AND, quoted phrases, OR and
            # exclusions. SQL parameters keep query syntax separate from SQL.
            if field=='title':
                for text in [query]+expansions:
                    add("""SELECT c.id,65,'title_terms' FROM research_candidates c
                      WHERE to_tsvector('simple',c.title) @@ websearch_to_tsquery('simple',%s)""",[text])
        if field=='author':
            add("""SELECT c.id,65,'author_terms' FROM research_candidates c
              WHERE to_tsvector('simple',COALESCE(c.metadata->'authors','[]'::jsonb)::text)
                @@ websearch_to_tsquery('simple',%s)""",[query])
        if field=='all':
            for text in [query]+expansions:
                add("""SELECT c.id,20,'metadata_terms' FROM research_candidates c
                  WHERE to_tsvector('simple',c.title||' '||c.metadata::text) @@ websearch_to_tsquery('simple',%s)""",[text])
            if substring and not short_word:
                add("SELECT c.id,60,'source_url' FROM research_candidates c WHERE c.canonical_url ILIKE %s ESCAPE '!'",[pattern])
            if substring:
                entity_predicate="e.name ~* %s" if short_word else "e.name ILIKE %s ESCAPE '!'"
                add("""SELECT r.candidate_id,50,'source_entity_name' FROM research_entity_evidence r
                  JOIN research_entities e ON r.entity_id=e.id WHERE """+entity_predicate+" AND r.status NOT IN ('rejected','disputed','invalidated')",[word_pattern if short_word else pattern])
            if key and not syntax_query:
                alias_predicate,alias_params=_alias_predicate(query)
                add("""SELECT r.candidate_id,95,'source_project_alias' FROM research_entity_evidence r
                  WHERE r.status NOT IN ('rejected','disputed','invalidated') AND r.evidence ? 'project_aliases'
                  AND EXISTS(SELECT 1 FROM jsonb_array_elements_text(COALESCE(r.evidence->'project_aliases','[]')) p
                    WHERE """+alias_predicate+')',alias_params)
    return 'WITH '+(', '.join(prefilters)+', ' if prefilters else '')+'raw_matches(id,rank,channel) AS ('+' UNION ALL '.join(parts)+')'+CANONICAL_MATCHES,prefilter_args+args,expansions


def search(query='',kind=None,offset=0,limit=50,start_date=None,end_date=None,include_unknown_dates=False,
           *,field='all',sort='relevance',category=None,stage='all'):
    """Indexed flexible retrieval, with truthful dates and source provenance."""
    for value in (start_date,end_date):
        if value:date.fromisoformat(value)
    if start_date and end_date and start_date>end_date:raise ValueError('Date range is reversed')
    if field not in ('all','title','author','identifier'):raise ValueError('Unknown search field')
    if sort not in ('relevance','newest','oldest','updated'):raise ValueError('Unknown search sort')
    if stage not in ('all','fulltext','analyzed','code','metadata'):raise ValueError('Unknown research stage')
    if category and not re.fullmatch(r'[A-Za-z][A-Za-z0-9.-]{0,49}',category):raise ValueError('Invalid source category')
    query=str(query).strip()[:500];limit=min(200,max(1,int(limit)));offset=max(0,int(offset))
    with store.connection() as conn:
        # A query can never occupy a web worker indefinitely under DB pressure.
        conn.execute("SET LOCAL statement_timeout='12000ms'")
        conn.execute("SET LOCAL work_mem='16MB'")
        organizations=organization_matches(query,conn) if field=='all' else []
        org_ids=[row['entity_id'] for row in organizations]
        if query:
            matched,params,expansions=_raw_matches(query,field,org_ids)
            origin=' JOIN matches m ON m.id=c.id '
            selection=',m.search_rank,m.search_match_channels'
        else:
            matched='';params=[];expansions=[];origin=''
            selection=",0 AS search_rank,ARRAY[]::text[] AS search_match_channels"
        original="COALESCE(c.metadata->>'first_submitted_at',c.metadata->>'first_submission_date')"
        first="CASE WHEN s.candidate_id IS NOT NULL THEN COALESCE(s.index_date,s.first_submitted_at) WHEN pg_input_is_valid(substring("+original+" FROM 1 FOR 10),'date') THEN substring("+original+" FROM 1 FOR 10)::date END"
        visible=""" WHERE (%s::text IS NULL OR c.kind=%s OR (%s::text='research' AND c.kind IN ('paper','research_output')))
          AND NOT EXISTS(SELECT 1 FROM candidate_aliases a WHERE a.alias_candidate_id=c.id AND a.status='resolved')
          AND NOT EXISTS(SELECT 1 FROM paper_work_aliases a WHERE a.alias_candidate_id=c.id AND a.status='resolved')"""
        common=params+[kind,kind,kind]
        if category:
            visible+=" AND COALESCE(c.metadata->'categories','[]'::jsonb) ? %s";common.append(category)
        fulltext="""SELECT a.id FROM research_artifacts a JOIN artifact_versions v ON v.id=a.current_version
          WHERE v.document->>'content_status' IN ('fulltext_acquired','full_text','fulltext')"""
        if stage in ('fulltext','metadata','analyzed'):
            selected=fulltext
            if stage=='analyzed':
                selected+=""" AND v.extraction->>'analysis_status' IN ('complete','completed','deep_analysis_complete','technical_analysis_complete')
                  AND v.extraction->'coverage'->>'deep_analysis_complete'='true'
                  AND COALESCE(v.document->'coverage'->>'truncated','false')<>'true'"""
            if stage=='metadata':visible+=' AND (c.artifact_id IS NULL OR c.artifact_id NOT IN ('+selected+'))'
            else:visible+=' AND c.artifact_id IN ('+selected+')'
        elif stage=='code':
            visible+=""" AND c.candidate_key IN (SELECT paper_key FROM paper_code_links
              WHERE status IN ('official_implementation','third_party_reproduction'))"""
        base=' FROM research_candidates c '+origin+' LEFT JOIN paper_index_state s ON s.candidate_id=c.id '
        # LIMIT narrow rows before hydrating wide metadata/evidence for EVERY
        # query mode, including broad multiword and short-term searches.
        prefix=(matched+', ' if matched else 'WITH ')+'''dated_candidates AS MATERIALIZED (
          SELECT c.id,s.submission_date_status,'''+first+' AS effective_index_date,COALESCE(s.date_lower_bound,'+first+') AS effective_lower,COALESCE(s.date_upper_bound,'+first+') AS effective_upper'+selection+''',c.last_seen_at AS effective_last_seen_at'''+base+visible+'''
        ), date_classified AS MATERIALIZED (
          SELECT d.*,
           ((%s::date IS NULL OR d.effective_lower>=%s::date)
             AND (%s::date IS NULL OR d.effective_upper<=%s::date)) AS fully_contained,
           ((%s::date IS NULL OR d.effective_upper>=%s::date)
             AND (%s::date IS NULL OR d.effective_lower<=%s::date)) AS interval_overlaps,
           (d.effective_lower IS NULL OR d.effective_upper IS NULL) AS missing_date
          FROM dated_candidates d
        ), filtered AS MATERIALIZED (
          SELECT * FROM date_classified d WHERE fully_contained
            OR (%s AND (missing_date OR (interval_overlaps AND NOT fully_contained)))
        )'''
        bound_params=[start_date,start_date,end_date,end_date,start_date,start_date,end_date,end_date,
                      bool(include_unknown_dates and (start_date or end_date))]
        ordering={'relevance':'search_rank DESC,effective_last_seen_at DESC,id',
                  'updated':'effective_last_seen_at DESC,id',
                  'newest':'effective_lower DESC NULLS LAST,effective_upper DESC NULLS LAST,id',
                  'oldest':'effective_lower ASC NULLS LAST,effective_upper ASC NULLS LAST,id'}[sort]
        prefix+=''', page_candidates AS MATERIALIZED (
          SELECT *,row_number() OVER (ORDER BY '''+ordering+''') AS page_order
          FROM filtered ORDER BY '''+ordering+''' LIMIT %s OFFSET %s
        )'''
        result=conn.execute(prefix+''' SELECT
          (SELECT count(*) FROM dated_candidates) AS all_dates,
          (SELECT count(*) FROM date_classified WHERE missing_date) AS missing_dates,
          (SELECT count(*) FROM date_classified WHERE interval_overlaps AND NOT fully_contained AND NOT missing_date) AS ambiguous_intervals,
          (SELECT count(*) FROM dated_candidates WHERE effective_lower IS NOT NULL
             AND left(COALESCE(submission_date_status,''),9)<>'verified_') AS unverified_dates,
          (SELECT count(*) FROM filtered) AS total,
          (SELECT COALESCE(jsonb_agg(to_jsonb(page) ORDER BY page.page_order),'[]'::jsonb) FROM (
            SELECT c.*,s.relevance AS taxonomy_relevance,s.first_submitted_at AS normalized_first_submitted_at,
                   s.index_date,s.date_basis,s.date_precision,s.submission_date_status,s.submission_date_evidence,
                   s.date_lower_bound,s.date_upper_bound,f.effective_lower AS normalized_date_lower_bound,
                   f.effective_upper AS normalized_date_upper_bound,f.fully_contained AS date_interval_within_scope,
                   f.search_rank,f.search_match_channels,f.page_order,
                   COALESCE(av.document->>'content_status' IN ('fulltext_acquired','full_text','fulltext'),false) AS fulltext_available,
                   COALESCE(av.document->>'content_status' IN ('fulltext_acquired','full_text','fulltext')
                     AND av.extraction->>'analysis_status' IN ('complete','completed','deep_analysis_complete','technical_analysis_complete')
                     AND av.extraction->'coverage'->>'deep_analysis_complete'='true'
                     AND COALESCE(av.document->'coverage'->>'truncated','false')<>'true',false) AS technical_analysis_complete,
                   ARRAY(SELECT DISTINCT l.status FROM paper_code_links l WHERE l.paper_key=c.candidate_key
                     AND l.status IN ('official_implementation','third_party_reproduction')) AS code_link_statuses
            FROM page_candidates f JOIN research_candidates c ON c.id=f.id
            LEFT JOIN paper_index_state s ON s.candidate_id=c.id
            LEFT JOIN research_artifacts art ON art.id=c.artifact_id
            LEFT JOIN artifact_versions av ON av.id=art.current_version
           ) page) AS items''',common+bound_params+[limit,offset]).fetchone()
        counts=result;total=result['total'];rows=result['items']
        for row in rows:row.pop('page_order',None);row['search_matches']=[]
        if rows and (org_ids or any('source_project_alias' in r['search_match_channels'] for r in rows)):
            alias_predicate,alias_params=_alias_predicate(query)
            proofs=conn.execute('''SELECT r.candidate_id,r.version_id,r.entity_id,r.relation_type,r.status,r.evidence
              FROM research_entity_evidence r WHERE
               (r.entity_id=ANY(%s::text[]) OR (r.evidence ? 'project_aliases' AND
                 EXISTS(SELECT 1 FROM jsonb_array_elements_text(r.evidence->'project_aliases') p
                         WHERE '''+alias_predicate+''')))
               AND r.status NOT IN ('rejected','disputed','invalidated')
                AND (r.candidate_id=ANY(%s::text[]) OR EXISTS(SELECT 1 FROM paper_work_aliases a WHERE a.alias_candidate_id=r.candidate_id AND a.canonical_candidate_id=ANY(%s::text[]) AND a.status='resolved'))''',
                [org_ids]+alias_params+[[r['id'] for r in rows],[r['id'] for r in rows]]).fetchall()
            aliases={r['alias_candidate_id']:r['canonical_candidate_id'] for r in conn.execute("SELECT alias_candidate_id,canonical_candidate_id FROM paper_work_aliases WHERE status='resolved' AND alias_candidate_id=ANY(%s::text[])",
                ([proof['candidate_id'] for proof in proofs],)).fetchall()}
            by_id={row['id']:row for row in rows}
            for proof in proofs:
                target=by_id.get(aliases.get(proof['candidate_id'],proof['candidate_id']))
                if target:target['search_matches'].append(proof)
    return {'items':rows,'total':total,'offset':offset,'limit':limit,'has_more':offset+len(rows)<total,'data_as_of':store.timestamp(),
       'applied_filters':{'field':field,'sort':sort,'category':category,'stage':stage,'kind':kind},
       'date_filter':{'start':start_date,'end':end_date,'unknown_dates_excluded_when_filtering':bool((start_date or end_date) and not include_unknown_dates),
                      'matching_unknown_dates':counts['missing_dates']+counts['ambiguous_intervals'],'matching_all_dates':counts['all_dates'],
                      'matching_missing_dates':counts['missing_dates'],'matching_ambiguous_date_intervals':counts['ambiguous_intervals'],
                      'matching_unverified_date_claims':counts['unverified_dates'],
                      'date_basis':'Only fully contained source date intervals enter date-filtered results. Month precision retains month bounds and never invents a submission day. Verification status/evidence are separate; retrieval totals are not coverage acceptance.'},
       'search':{'query':query,'version':VERSION,'mode':'organization_source_relations' if org_ids else 'metadata_and_source_terms','organization_alias_matches':organizations,
                 'query_expansions':expansions,'syntax':'Words match in any order; double quotes require a phrase; OR and -exclusions are supported in text terms. Chinese topic translations are explicit retrieval aids.',
                 'ranking':'Exact identifier/current title, explicit organization, historical/project titles, URL, source entity, metadata terms',
                 'boundary':'Search matches do not independently verify company ownership, author identity, fulltext reading or experiments'},
       'analysis_boundary':'Metadata discovery and explicit source relations are not completed fulltext technical analysis'}
