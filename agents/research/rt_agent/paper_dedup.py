"""Evidence-preserving paper aliases from exact DOI/arXiv claims only.

Names, titles, topic similarity, citations and company affiliation are never
identity evidence. Read all stored metadata versions before resolving a batch.
No production work runs on import; callers explicitly own the transaction.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from urllib.parse import unquote,urlsplit

from psycopg.types.json import Jsonb
from . import store

RULE_VERSION='paper-exact-identifiers-v1'
FIELDS=('doi','DOI','dois','arxiv_id','canonical_arxiv_id','arxiv','id','oai_identifier','identifiers')
ASCII_CASE=str.maketrans('ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')


def _hash(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()


def normalize_doi(value):
    if not isinstance(value,str):return None
    value=value.strip()
    if value.lower().startswith('doi:'):value=value[4:].strip()
    if value.lower().startswith(('http://','https://')):
        try:
            url=urlsplit(value)
            if url.hostname not in ('doi.org','dx.doi.org','www.doi.org') or url.username or url.password:return None
            value=unquote(url.path.lstrip('/'))
        except ValueError:return None
    # Do not extract identifiers from mixed citation text or split a DOI field.
    if not re.fullmatch(r'10\.\d{4,9}/[^\s<>]+',value) or len(re.findall(r'10\.\d{4,9}/',value))!=1:return None
    return value.translate(ASCII_CASE)


def normalize_arxiv(value):
    if not isinstance(value,str):return None
    value=value.strip()
    if value.lower().startswith(('http://','https://')):
        try:
            url=urlsplit(value)
            if url.hostname not in ('arxiv.org','www.arxiv.org','export.arxiv.org') or url.username or url.password:return None
            match=re.fullmatch(r'/(?:abs|pdf|html)/(.+?)(?:\.pdf)?/?',url.path)
            if not match:return None
            value=unquote(match[1])
        except ValueError:return None
    value=re.sub(r'^(?:oai:arxiv\.org:|arxiv:)','',value,flags=re.I)
    match=re.fullmatch(r'(\d{4}\.\d{4,5}|[a-z][a-z0-9.-]*/\d{7})(?:v[1-9]\d*)?',value,re.I)
    if not match:return None
    canonical=match[1].casefold();number=canonical.rsplit('/',1)[-1]
    if not 1<=int(number[2:4])<=12:return None
    return canonical


def collect_claims(candidates,versions):
    """Return normalized claims with immutable field/version/URL/raw-value proof."""
    claims={};known={row['id']:row for row in candidates if row.get('kind','paper')=='paper'}
    def add(cid,vid,field,raw,source,kind):
        values=raw if isinstance(raw,list) else [raw]
        for index,value in enumerate(values):
            normalized=(normalize_doi if kind=='doi' else normalize_arxiv)(value)
            if not normalized:continue
            proof={'candidate_id':cid,'version_id':vid,'source_url':source,'locator':{'field':field},
                   'raw_value':value,'identifier_type':kind,'identifier_value':normalized,
                   'claim_boundary':'Source identifier claim only; no title, person, company, code ownership or independent experiment inference'}
            if isinstance(raw,list):proof['locator']['index']=index
            key=_hash(proof)
            claims[key]={'claim_key':key,'candidate_id':cid,'version_id':vid,
                         'identifier_type':kind,'identifier_value':normalized,'evidence':proof}
    def metadata(cid,vid,meta,source):
        if not isinstance(meta,dict):return
        for field in ('doi','DOI','dois'):add(cid,vid,'metadata.'+field,meta.get(field),source,'doi')
        for field in ('arxiv_id','canonical_arxiv_id','arxiv','id','oai_identifier'):
            add(cid,vid,'metadata.'+field,meta.get(field),source,'arxiv')
        nested=meta.get('identifiers')
        if isinstance(nested,dict):
            for field in ('doi','DOI'):add(cid,vid,'metadata.identifiers.'+field,nested.get(field),source,'doi')
            for field in ('arxiv','arxiv_id'):add(cid,vid,'metadata.identifiers.'+field,nested.get(field),source,'arxiv')
    for cid,row in known.items():
        source=row.get('canonical_url')
        metadata(cid,None,row.get('metadata'),source)
        add(cid,None,'candidate_key',row.get('candidate_key'),source,'arxiv')
        add(cid,None,'canonical_url',source,source,'arxiv')
    for version in versions:
        cid=version['candidate_id']
        if cid not in known:continue
        source=version.get('source_url') or known[cid].get('canonical_url')
        metadata(cid,version['id'],version.get('metadata'),source)
        add(cid,version['id'],'source_url',source,source,'arxiv')
    return sorted(claims.values(),key=lambda claim:claim['claim_key'])


class _Groups:
    def __init__(self,ids):self.parent={value:value for value in ids}
    def root(self,value):
        while self.parent[value]!=value:
            self.parent[value]=self.parent[self.parent[value]];value=self.parent[value]
        return value
    def join(self,values):
        values=list(values)
        if values:
            first=self.root(values[0])
            for value in values[1:]:self.parent[self.root(value)]=first
    def groups(self):
        result={}
        for value in self.parent:result.setdefault(self.root(value),set()).add(value)
        return list(result.values())


def _oldest(row):
    value=row.get('first_seen_at')
    try:
        when=value.timestamp() if isinstance(value,datetime) else datetime.fromisoformat(value.replace('Z','+00:00')).timestamp()
    except (ValueError,TypeError,AttributeError):when=float('inf')
    arxiv=normalize_arxiv(row.get('candidate_key')) or normalize_arxiv(row.get('canonical_url'))
    return (0 if arxiv else 1,when,row['id'])


def plan_papers(candidates,versions,aliases=(),candidate_ids=None):
    """Pure global identity plan. A supplied batch limits writes, never collision checks."""
    candidates=[row for row in candidates if row.get('kind','paper')=='paper']
    return plan_claims(candidates,collect_claims(candidates,versions),aliases,candidate_ids)


def plan_claims(candidates,claims,aliases=(),candidate_ids=None):
    """The same identity graph, using already persisted original field claims.

    Callers must supply the COMPLETE global connected component, including all
    stored version claims and existing alias edges; batch-local plans are unsafe.
    """
    rows={row['id']:row for row in candidates if row.get('kind','paper')=='paper'}
    claims=[claim for claim in claims if claim['candidate_id'] in rows]
    by_id={cid:[] for cid in rows};by_identifier={};arxiv_ids={cid:set() for cid in rows}
    for claim in claims:
        cid=claim['candidate_id'];by_id[cid].append(claim)
        key=(claim['identifier_type'],claim['identifier_value'])
        by_identifier.setdefault(key,set()).add(cid)
        if key[0]=='arxiv':arxiv_ids[cid].add(key[1])
    full=_Groups(rows)
    for group in by_identifier.values():full.join(group)
    all_components=full.groups();safe=_Groups(rows);reviews=[]
    for component in all_components:
        ids=set().union(*(arxiv_ids[cid] for cid in component))
        if len(ids)>1:
            reviews.append({'reason':'exact_identifier_component_has_multiple_arxiv_ids','candidate_ids':sorted(component),
                            'arxiv_ids':sorted(ids)})
        else:safe.join(component)
    # A DOI collision cannot merge different preprints. Consistent exact arXiv
    # duplicates remain resolvable even inside an otherwise ambiguous component.
    for (kind,value),group in by_identifier.items():
        if kind=='arxiv':safe.join(cid for cid in group if len(arxiv_ids[cid])==1)
    existing={row['alias_candidate_id']:row for row in aliases if row['alias_candidate_id'] in rows and row['canonical_candidate_id'] in rows}
    cycles=set()
    for start in existing:
        path=[];current=start
        while current in existing and existing[current]['status']=='resolved':
            if current in path:
                cycles.update(path[path.index(current):]);break
            path.append(current);current=existing[current]['canonical_candidate_id']
    blocked=set();demotions=[]
    for alias,prior in existing.items():
        target=prior['canonical_candidate_id']
        reason=('existing_alias_cycle' if alias in cycles else
                'existing_alias_has_no_safe_exact_identifier_path' if safe.root(alias)!=safe.root(target) else
                'existing_needs_review_binding_preserved' if prior['status']=='needs_review' else None)
        if reason:
            blocked.update((safe.root(alias),safe.root(target)))
            reviews.append({'reason':reason,'candidate_ids':sorted({alias,target}),
                            'existing_canonical_candidate_id':target})
            if prior['status']=='resolved':demotions.append({'prior':prior,'reason':reason})
    # Expand batch scope through all exact claims and existing alias edges. An
    # out-of-batch arXiv ID therefore still blocks an unsafe DOI proposal.
    scope=set(rows) if candidate_ids is None else set(candidate_ids)&rows.keys()
    changed=True
    while changed:
        previous=len(scope)
        for component in all_components:
            if scope&component:scope.update(component)
        for alias,prior in existing.items():
            pair={alias,prior['canonical_candidate_id']}
            if scope&pair:scope.update(pair)
        changed=len(scope)!=previous
    planned=[]
    for component in safe.groups():
        if len(component)<2 or not component&scope or safe.root(next(iter(component))) in blocked:continue
        canonical=min((rows[cid] for cid in component),key=_oldest)['id']
        proof={'rule_version':RULE_VERSION,'basis':'exact_identifier_component','candidate_ids':sorted(component),
               'claim_keys':sorted(claim['claim_key'] for cid in component for claim in by_id[cid]),
               'identifiers':sorted({(claim['identifier_type'],claim['identifier_value']) for cid in component for claim in by_id[cid]}),
               'canonical_rule':'Prefer an arXiv source candidate; otherwise earliest first_seen_at then lexical ID',
               'claim_boundary':'Paper identity only; all source candidates, versions, URLs and evidence remain intact'}
        for cid in sorted(component-{canonical}):
            prior=existing.get(cid)
            if prior and prior['canonical_candidate_id']==canonical and prior['status']=='resolved':continue
            planned.append({'alias_candidate_id':cid,'canonical_candidate_id':canonical,'evidence':proof,'prior':prior})
    selected_claims=[claim for claim in claims if claim['candidate_id'] in scope]
    selected_reviews=[]
    for review in reviews:
        if not set(review['candidate_ids'])&scope:continue
        review=dict(review,claim_keys=sorted(claim['claim_key'] for cid in review['candidate_ids'] for claim in by_id[cid]))
        review['conflict_key']=_hash([RULE_VERSION,review['reason'],review['candidate_ids'],review.get('arxiv_ids')])
        selected_reviews.append(review)
    return {'claims':selected_claims,'aliases':planned,'reviews':selected_reviews,
            'demotions':[item for item in demotions if item['prior']['alias_candidate_id'] in scope],
            'stats':{'candidates_scanned':len(rows),'candidates_in_scope':len(scope),'identifier_claims_seen':len(selected_claims),
                     'review_groups':len(selected_reviews)}}


def resolved_alias_filter(table_alias='c'):
    """SQL predicate for visible work roots; review bindings never hide records."""
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',table_alias):raise ValueError('Invalid SQL table alias')
    return f"NOT EXISTS (SELECT 1 FROM paper_work_aliases pwa WHERE pwa.alias_candidate_id={table_alias}.id AND pwa.status='resolved')"


def canonical_id_sql(table_alias='c'):
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',table_alias):raise ValueError('Invalid SQL table alias')
    return f"COALESCE((SELECT pwa.canonical_candidate_id FROM paper_work_aliases pwa WHERE pwa.alias_candidate_id={table_alias}.id AND pwa.status='resolved'),{table_alias}.id)"


def resolve_papers(conn=None,candidate_ids=None):
    """Persist an additive plan, explicitly invoked by the owning pipeline.

    Accept an existing connection, or resolve_papers(candidate_ids=[...]). The
    global scan is necessary even for one newly normalized candidate.
    """
    if conn is not None and not hasattr(conn,'execute'):
        if candidate_ids is not None:raise TypeError('Candidate IDs supplied twice')
        candidate_ids=conn;conn=None
    if isinstance(candidate_ids,str):candidate_ids=[candidate_ids]
    if conn is None:
        with store.connection() as owned:return resolve_papers(owned,candidate_ids)
    conn.execute('SELECT pg_advisory_xact_lock(18780011)')
    fields=','.join("'%s',metadata->'%s'"%(key,key) for key in FIELDS)
    projection='jsonb_strip_nulls(jsonb_build_object('+fields+')) AS metadata'
    candidates=conn.execute('SELECT id,kind,candidate_key,canonical_url,first_seen_at,'+projection+" FROM research_candidates WHERE kind='paper'").fetchall()
    versions=conn.execute('SELECT v.id,v.candidate_id,v.source_url,'+projection.replace('metadata->','v.metadata->')+
                          " FROM candidate_versions v JOIN research_candidates c ON c.id=v.candidate_id WHERE c.kind='paper'").fetchall()
    existing=conn.execute('SELECT * FROM paper_work_aliases FOR UPDATE').fetchall()
    plan=plan_papers(candidates,versions,existing,candidate_ids)
    return persist_plan(conn,plan)


def persist_plan(conn,plan):
    """Persist an evidenced graph plan; retain the original aliases/events."""
    stats=dict(plan['stats'],claims_added=0,aliases_added=0,aliases_retargeted_safe=0,aliases_needs_review=0,conflicts_added=0)
    # One statement per metadata batch, rather than one round trip per claim.
    for offset in range(0,len(plan['claims']),1000):
        chunk=[dict(claim,id=store.identifier()) for claim in plan['claims'][offset:offset+1000]]
        added=conn.execute('''WITH inserted AS (
          INSERT INTO paper_identifier_claims(id,claim_key,candidate_id,version_id,identifier_type,identifier_value,evidence)
          SELECT id,claim_key,candidate_id,version_id,identifier_type,identifier_value,evidence
          FROM jsonb_to_recordset(%s) AS x(id text,claim_key text,candidate_id text,version_id text,
               identifier_type text,identifier_value text,evidence jsonb)
          ON CONFLICT(claim_key) DO NOTHING RETURNING 1)
          SELECT count(*) n FROM inserted''',(Jsonb(chunk),)).fetchone()
        stats['claims_added']+=added['n']
    def event(alias,target,prior,status,proof):
        key=_hash([RULE_VERSION,alias,target,prior,status,proof])
        conn.execute('''INSERT INTO paper_work_alias_events(id,event_key,alias_candidate_id,canonical_candidate_id,
           previous_canonical_candidate_id,status,rule_version,evidence) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT(event_key) DO NOTHING''',(store.identifier(),key,alias,target,prior,status,RULE_VERSION,Jsonb(proof)))
    for item in plan['demotions']:
        prior=item['prior'];alias=prior['alias_candidate_id'];target=prior['canonical_candidate_id']
        proof={'reason':item['reason'],'prior_evidence':prior['evidence'],'canonical_target_preserved':True}
        conn.execute("UPDATE paper_work_aliases SET status='needs_review',updated_at=now() WHERE alias_candidate_id=%s",(alias,))
        event(alias,target,target,'needs_review',proof);stats['aliases_needs_review']+=1
    for review in plan['reviews']:
        added=conn.execute('''INSERT INTO paper_work_conflicts(id,conflict_key,reason,candidate_ids,evidence)
          VALUES(%s,%s,%s,%s,%s) ON CONFLICT(conflict_key) DO NOTHING RETURNING id''',
          (store.identifier(),review['conflict_key'],review['reason'],Jsonb(review['candidate_ids']),Jsonb(review))).fetchone()
        stats['conflicts_added']+=bool(added)
    for item in plan['aliases']:
        alias=item['alias_candidate_id'];target=item['canonical_candidate_id'];prior=item['prior'];proof=item['evidence']
        if prior:
            conn.execute("UPDATE paper_work_aliases SET canonical_candidate_id=%s,evidence=%s,updated_at=now() WHERE alias_candidate_id=%s AND status='resolved'",
                         (target,Jsonb(proof),alias));stats['aliases_retargeted_safe']+=1
        else:
            conn.execute('''INSERT INTO paper_work_aliases(id,alias_candidate_id,canonical_candidate_id,status,rule_version,evidence)
                VALUES(%s,%s,%s,'resolved',%s,%s)''',(store.identifier(),alias,target,RULE_VERSION,Jsonb(proof)));stats['aliases_added']+=1
        event(alias,target,prior['canonical_candidate_id'] if prior else None,'resolved',
              dict(proof,prior_evidence=prior['evidence']) if prior else proof)
    return stats
