"""Build a source-bound synthesis from every completed partition, without publishing."""
import hashlib
import json
from company_profile_chunk_plan import partition

def synthesis_case(full_case,rows):
    expected={r['chunk_hash'] for r in partition(full_case)}
    received={r['chunk_hash'] for r in rows if r['status']=='succeeded'}
    if received!=expected:raise ValueError('INCOMPLETE_SOURCE_PARTITIONS')
    units=[];seen={};findings=[]
    manifest_by_note={entry['note_id']:entry for entry in full_case.get('source_manifest',[])}
    for row in sorted(rows,key=lambda r:r['chunk_index']):
        profile=row['profile'];local=row['case_data']['units']
        summary={'chunk_index':row['chunk_index'],'fields':{},'primary_sector':profile['primary_sector'],
                 'sector_reason':profile['sector_reason'],'candidate_sectors':profile['candidate_sectors'],
                 'conflicts':profile['conflicts'],'technology_tags':profile['technology_tags']}
        def indices(proofs):
            result=[]
            for proof in proofs:
                quote=proof['evidence_text']
                matched=next((u for u in local if u['note_id']==proof['source_note_id']
                    and u['type']==proof['evidence_type'] and u.get('image_id')==proof.get('image_id')
                    and quote in u['text'] and u.get('offset',0)+u['text'].index(quote)==proof['source_offset']),None)
                if matched is None:raise ValueError('CHUNK_QUOTE_SOURCE_MISMATCH')
                key=(proof['source_note_id'],proof.get('image_id'),proof['source_offset'],quote)
                if key not in seen:
                    seen[key]=len(units)
                    units.append({**matched,'text':quote,'offset':proof['source_offset'],'truncated':False,
                        'source_context':{k:manifest_by_note.get(proof['source_note_id'],{}).get(k)
                            for k in ('url','author','published_at','collected_at','title','association_method',
                                      'matched_aliases','match_kinds','trusted_attribution')}})
                result.append(seen[key])
            return result
        for field,value in profile['fields'].items():
            summary['fields'][field]=None if not value else {'extracted_value':value['extracted_value'],
                'evidence_unit_indices':indices(value['evidence'])}
        summary['sector_evidence_unit_indices']=indices(profile['sector_evidence'])
        findings.append(summary)
    digest=hashlib.sha256(json.dumps(['complete-partition-synthesis-1',full_case['input_hash'],findings,units],
        ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
    return {**full_case,'units':units,'chunk_index':-1,'chunk_hash':digest,'prior_findings':findings,
            'omitted_units':0,'truncated_units':0,'partial_source_partition':False,
            'source_coverage':{'method':'complete_source_partitions','completed_partitions':len(expected),
                'full_source_units':len(full_case['units']),'full_source_characters':sum(len(u['text']) for u in full_case['units'])}}

def enqueue(c,w):
    rows=c.execute("""select c.*,j.input_hash expected_hash from companies c join company_profile_jobs j on j.company_id=c.id
        where j.status='context_review_required' and c.merged_into is null and c.status<>'extraction_rejected'
        order by c.id""").fetchall()
    count=0
    for company in rows:
        chunks=c.execute('''select * from company_profile_chunk_jobs where company_id=%s and input_hash=%s
            and chunk_index>=0 order by chunk_index''',(company['id'],company['expected_hash'])).fetchall()
        if not chunks or any(r['status']!='succeeded' for r in chunks):continue
        full=w.build_case(c,company,max_characters=100000000,max_unit_characters=None)
        if full['input_hash']!=company['expected_hash']:continue
        case=synthesis_case(full,chunks)
        c.execute('''insert into company_profile_chunk_jobs(company_id,input_hash,chunk_hash,chunk_index,case_data)
            values(%s,%s,%s,-1,%s) on conflict do nothing''',
            (company['id'],full['input_hash'],case['chunk_hash'],w.s.Jsonb(case)))
        count+=1
    return {'ready_for_synthesis':count}

def publish(c,w,row,profile):
    company=c.execute('select * from companies where id=%s',(row['company_id'],)).fetchone()
    fresh=w.build_case(c,company,max_characters=100000000,max_unit_characters=None)
    if fresh['input_hash']!=row['input_hash'] or company['merged_into'] or company['status']=='extraction_rejected':
        raise ValueError('STALE_SYNTHESIS_SOURCE')
    chunks=c.execute('''select * from company_profile_chunk_jobs where company_id=%s and input_hash=%s
        and chunk_index>=0 order by chunk_index''',(row['company_id'],row['input_hash'])).fetchall()
    verified=synthesis_case(fresh,chunks)
    if verified['chunk_hash']!=row['chunk_hash']:raise ValueError('STALE_SYNTHESIS_PARTITIONS')
    old=c.execute('select profile from company_profile_current where company_id=%s',(row['company_id'],)).fetchone()
    previous=old['profile'] if old else {}
    profile['source_coverage']=verified['source_coverage']
    profile['revision_comparison']={'original_core_business':(previous.get('fields',{}).get('core_business') or {}).get('extracted_value'),
        'updated_core_business':(profile['fields'].get('core_business') or {}).get('extracted_value'),
        'previous_sector':previous.get('primary_sector'),'updated_sector':profile['primary_sector'],
        'source_note_ids':fresh['source_note_ids'],'previous_version':previous.get('prompt_version'),
        'current_version':profile['prompt_version'],'updated_at':profile['extracted_at']}
    version=c.execute('''insert into company_profile_versions(company_id,input_hash,profile,previous_value)
        values(%s,%s,%s,%s) on conflict(company_id,input_hash) do update set input_hash=excluded.input_hash returning id''',
        (row['company_id'],row['input_hash'],w.s.Jsonb(profile),w.s.Jsonb(previous))).fetchone()['id']
    c.execute('''insert into company_profile_current(company_id,version_id,primary_sector,profile)
        values(%s,%s,%s,%s) on conflict(company_id) do update set version_id=excluded.version_id,
        primary_sector=excluded.primary_sector,profile=excluded.profile,updated_at=now()''',
        (row['company_id'],version,profile['primary_sector'],w.s.Jsonb(profile)))
    c.execute("""update company_profile_jobs set status='succeeded',error=null,updated_at=now(),
        case_data=case_data||%s where company_id=%s and input_hash=%s""",
        (w.s.Jsonb({'omitted_units':0,'truncated_units':0,'source_coverage':verified['source_coverage']}),row['company_id'],row['input_hash']))
