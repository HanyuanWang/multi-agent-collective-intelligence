"""Profile data for the existing entity directory; no separate product page."""
import os
import uuid
from urllib.parse import urlsplit,urlunsplit,parse_qsl,urlencode
import pg_store as s
from fastapi import APIRouter, HTTPException
from company_profile_contract import FIELDS, CODES, PENDING
from entity_classification_rules import _taxonomy

router = APIRouter(prefix='/api/entities/profiles')
LABELS = _taxonomy.PROFILE_SECTORS
if tuple(LABELS) != CODES:
    raise RuntimeError('SHARED_PROFILE_TAXONOMY_MISMATCH')

def safe_source_url(value):
    if not value:return None
    try:
        parsed=urlsplit(value)
        if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password:return None
        query=urlencode([(k,v) for k,v in parse_qsl(parsed.query,keep_blank_values=True)
                         if k.casefold() not in ('xsec_token','access_token','api_key','refresh_token')])
        return urlunsplit((parsed.scheme,parsed.netloc,parsed.path,query,''))
    except Exception:return None


def compact(row):
    profile = row.pop('profile', None) or {}
    row['fields'] = {k:v for k,v in profile.get('fields',{}).items()
                     if isinstance(v,dict) and v.get('extracted_value') and v.get('evidence')}
    row['primary_sector'] = profile.get('primary_sector',PENDING)
    row['sector_label'] = LABELS.get(row['primary_sector'],'主赛道待分类')
    row['sector_reason'] = profile.get('sector_reason')
    row['technology_tags'] = profile.get('technology_tags',[])
    row['conflicts'] = profile.get('conflicts',[])
    row['sector_evidence'] = profile.get('sector_evidence',[])
    row['candidate_sectors'] = profile.get('candidate_sectors',[])
    row['taxonomy_version'] = profile.get('taxonomy_version')
    row['previous_profile_awaiting_update']=bool(profile and row.get('extraction_status') not in ('succeeded',))
    for value in row['fields'].values():
        for evidence in value.get('evidence',[]):evidence['source_url']=safe_source_url(evidence.get('source_url'))
    for evidence in row['sector_evidence']:
        evidence['source_url']=safe_source_url(evidence.get('source_url'))
    for source in row.get('sources') or []:source['url']=safe_source_url(source.get('url'))
    return row


BASE = ''' from companies c left join company_profile_current p on p.company_id=c.id
 left join lateral (select status,case_data,error from company_profile_jobs j where j.company_id=c.id
 order by created_at desc,input_hash limit 1) j on true
 where c.merged_into is null and c.status<>'extraction_rejected' '''
SELECT = '''select c.id company_id,c.name,p.profile,p.updated_at,
 coalesce(j.status,'not_queued') extraction_status,j.error processing_error,
 coalesce((j.case_data->>'source_count')::int,0) source_note_count,
 coalesce((j.case_data->>'additional_candidate_note_count')::int,0) candidate_source_note_count,
 coalesce((j.case_data->>'omitted_units')::int,0) omitted_source_units,
 coalesce((j.case_data->>'truncated_units')::int,0) truncated_source_units,
 coalesce((select jsonb_agg(jsonb_build_object('note_id',item->>'note_id','url',item->>'url',
 'title',item->>'title','author',item->>'author','published_at',item->>'published_at',
 'association_method',item->>'association_method','matched_aliases',item->'matched_aliases',
 'match_kinds',item->'match_kinds'))
 from jsonb_array_elements(coalesce(j.case_data->'source_manifest','[]'::jsonb)) item),'[]'::jsonb) sources'''


def founders(c,cid):
    from entity_people_store import valid_evidence
    rows=c.execute("""select p.name,p.public_handle,r.note_id,r.evidence
        from entity_person_companies r join entity_people p using(person_id)
        where r.company_id=%s and r.relation='founder' and p.merged_into is null
        and p.startup_status='FOUNDER_CONFIRMED'""",(cid,)).fetchall()
    return [r for r in rows if valid_evidence(c,r['evidence'],r['note_id'])]


@router.get('/coverage')
def coverage():
    with s.db() as c:
        rows = c.execute(SELECT+BASE).fetchall()
    n = len(rows)
    threshold = float(os.getenv('PROFILE_FIELD_HIDE_THRESHOLD','0.3'))
    if not 0 <= threshold <= 1:
        raise HTTPException(500,'Invalid field visibility configuration')
    counts = {f:sum(bool((r['profile'] or {}).get('fields',{}).get(f)) for r in rows) for f in FIELDS}
    # Core business/product columns remain discovery defaults even during backfill.
    essential = ('core_business','core_products','company_stage')
    visible = [f for f in FIELDS if f in essential or (counts[f]/n if n else 0)>=threshold]
    return {'total':n,'counts':counts,'ratios':{f:counts[f]/n if n else 0 for f in FIELDS},
            'visible_fields':visible,'hidden_fields':[f for f in FIELDS if f not in visible],
            'threshold':threshold,'sectors':LABELS}


@router.get('')
def companies(q:str='',sector:str='',offset:int=0):
    if sector and sector not in (*CODES,PENDING):
        raise HTTPException(400,'Invalid sector')
    where = BASE + ' and (c.name ilike %s or p.profile::text ilike %s)'
    args = ['%'+q+'%']*2
    if sector:
        where += " and coalesce(p.primary_sector,'PRIMARY_SECTOR_PENDING')=%s"
        args.append(sector)
    with s.db() as c:
        total = c.execute('select count(*) n'+where,args).fetchone()['n']
        rows = c.execute(SELECT+where+' order by c.name,c.id limit 30 offset %s',args+[max(0,offset)]).fetchall()
        for row in rows:
            row['founders']=founders(c,row['company_id'])
    return {'total':total,'items':[compact(r) for r in rows]}


@router.get('/{company_id}')
def company(company_id:str):
    try:
        cid = uuid.UUID(company_id)
    except ValueError:
        raise HTTPException(400,'Invalid company ID')
    with s.db() as c:
        row = c.execute(SELECT+BASE+' and c.id=%s',(cid,)).fetchone()
        if not row:
            raise HTTPException(404,'Company missing')
        row = compact(row)
        row['founders']=founders(c,cid)
        versions = c.execute('select id,input_hash,created_at,profile,previous_value from company_profile_versions where company_id=%s order by id desc',(cid,)).fetchall()
        row['versions']=[]
        for version in versions:
            previous=version['previous_value'] or {}
            current=version['profile']
            row['versions'].append({'id':version['id'],'input_hash':version['input_hash'],
                'created_at':version['created_at'],
                'original_core_business':(previous.get('fields',{}).get('core_business') or {}).get('extracted_value') or previous.get('core_business'),
                'updated_core_business':(current.get('fields',{}).get('core_business') or {}).get('extracted_value'),
                'previous_sector':previous.get('primary_sector'),'updated_sector':current['primary_sector'],
                'previous_version':previous.get('prompt_version') or previous.get('taxonomy_version'),
                'current_version':current['prompt_version']})
    return row
