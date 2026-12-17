"""Local, versioned mention index; a name match is not an identity assertion."""
import hashlib
import json
import re
from collections import defaultdict

DDL='''CREATE TABLE IF NOT EXISTS company_profile_candidate_links(
 company_id uuid REFERENCES companies(id),note_id text REFERENCES raw_notes(note_id),
 association_hash text,match_kinds text[] NOT NULL,matched_aliases text[] NOT NULL,
 active boolean NOT NULL DEFAULT true,created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(company_id,note_id,association_hash));
CREATE INDEX IF NOT EXISTS company_profile_candidate_links_active ON company_profile_candidate_links(company_id,note_id) WHERE active;
CREATE TABLE IF NOT EXISTS company_profile_candidate_index_state(
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),input_hash text NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT now());'''
POLICY='exact-name-candidates-v1'
GENERIC={'ai','agent','agents','intelligence','research','robotics','technology','technologies',
         '人工智能','智能科技','智能机器人','机器人','科技公司','有限公司'}

def usable_alias(alias):
    if not isinstance(alias,str):return False
    value=alias.strip().casefold()
    return value not in GENERIC and len(value)>=3

def refresh(c):
    if not c.execute("select to_regclass('company_profile_candidate_links') present").fetchone()['present']:
        return {'status':'index_not_installed'}
    if not c.execute('select pg_try_advisory_xact_lock(90261131) acquired').fetchone()['acquired']:
        return {'status':'index_refresh_in_progress'}
    from entity_gate import name_gate
    companies=c.execute('select id,name,merged_into,status from companies order by id').fetchall()
    by_id={r['id']:r for r in companies}
    def canonical(cid):
        seen=set()
        while cid in by_id and by_id[cid]['merged_into']:
            if cid in seen:return None
            seen.add(cid);cid=by_id[cid]['merged_into']
        row=by_id.get(cid)
        return cid if row and row['status']!='extraction_rejected' and not name_gate(row['name']) else None
    aliases=defaultdict(set)
    for row in companies:
        if not row['merged_into'] and canonical(row['id']) and usable_alias(row['name']):
            aliases[row['name'].strip().casefold()].add(row['id'])
    for row in c.execute('select company_id,alias from company_aliases where verified=true order by company_id,alias').fetchall():
        cid=canonical(row['company_id'])
        if cid and usable_alias(row['alias']):aliases[row['alias'].strip().casefold()].add(cid)
    records=[]
    for kind,query in [('NOTE_TEXT',"select note_id,note_id identity,body text from raw_notes where body is not null order by note_id"),
        ('IMAGE_OCR',"select a.note_id,e.evidence_id::text identity,e.evidence_text text from image_evidence e join image_assets a using(image_id) where e.extraction_confidence>=0.7 order by e.evidence_id")]:
        records.extend((kind,r) for r in c.execute(query).fetchall())
    digest=hashlib.sha256(POLICY.encode())
    digest.update(json.dumps({a:sorted(map(str,ids)) for a,ids in sorted(aliases.items())},sort_keys=True).encode())
    for kind,row in records:
        digest.update(json.dumps([kind,row['note_id'],row['identity'],row['text']],ensure_ascii=False).encode())
    fingerprint=digest.hexdigest()
    previous=c.execute('select input_hash from company_profile_candidate_index_state').fetchone()
    if previous and previous['input_hash']==fingerprint:return {'status':'unchanged'}
    pattern=re.compile(r'(?<![a-z0-9])(?:'+'|'.join(re.escape(a) for a in sorted(aliases,key=len,reverse=True))+r')(?![a-z0-9])',re.I) if aliases else re.compile(r'(?!)')
    matches=defaultdict(lambda:{'kinds':set(),'aliases':set(),'records':set()})
    for kind,row in records:
        for match in pattern.finditer(row['text'] or ''):
            alias=match.group().casefold()
            for cid in aliases.get(alias,()):
                item=matches[(cid,row['note_id'])]
                item['kinds'].add(kind);item['aliases'].add(alias)
                item['records'].add(kind+':'+row['identity']+':'+hashlib.sha256((row['text'] or '').encode()).hexdigest())
    active={(r['company_id'],r['note_id'],r['association_hash']) for r in c.execute('select company_id,note_id,association_hash from company_profile_candidate_links where active').fetchall()}
    desired={}
    for pair,item in matches.items():
        value={k:sorted(v) for k,v in item.items()}
        association=hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()
        desired[(*pair,association)]=value
    for key in active-desired.keys():
        c.execute('update company_profile_candidate_links set active=false where company_id=%s and note_id=%s and association_hash=%s',key)
    for key in desired.keys()-active:
        item=desired[key]
        c.execute('''insert into company_profile_candidate_links(company_id,note_id,association_hash,match_kinds,matched_aliases)
            values(%s,%s,%s,%s,%s) on conflict(company_id,note_id,association_hash) do update set active=true''',(*key,item['kinds'],item['aliases']))
    c.execute('''insert into company_profile_candidate_index_state(singleton,input_hash) values(true,%s)
        on conflict(singleton) do update set input_hash=excluded.input_hash,updated_at=now()''',(fingerprint,))
    return {'status':'updated','active_candidate_pairs':len(desired),'source_records':len(records)}

def note_candidates(c,company_id):
    if not c.execute("select to_regclass('company_profile_candidate_links') present").fetchone()['present']:return []
    return c.execute('select note_id,match_kinds,matched_aliases from company_profile_candidate_links where company_id=%s and active order by note_id',(company_id,)).fetchall()
