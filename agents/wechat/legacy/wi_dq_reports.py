"""Read-only, snapshot-consistent quality views; raw evidence is never rewritten."""
from __future__ import annotations
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
import re
import wi_db as db
from wi_delivery import sanitize

TABLES=('quality_runs','entity_assessments','verification_claims','verification_searches',
        'verification_sources','verification_evidence','verification_decisions',
        'verified_entities','verified_funding_events','quality_corrections','human_review_tasks')
BJ=timezone(timedelta(hours=8))


class QualityNotReady(RuntimeError):
    pass


def _read_snapshot(projection=False):
    with db.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        cutoff=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at']
        present={r['tablename'] for r in conn.execute('SELECT tablename FROM pg_tables WHERE schemaname=%s',(db.SCHEMA,)).fetchall()}
        missing=[name for name in TABLES if name not in present]
        if missing:raise QualityNotReady('数据质量核验层尚未部署，缺少数据库迁移007；不能将未部署显示为零核验结果')
        evidence_columns={r['column_name'] for r in conn.execute('''SELECT column_name FROM information_schema.columns
            WHERE table_schema=%s AND table_name='verification_evidence' ''',(db.SCHEMA,)).fetchall()}
        if not {'validity_status','validated_by','validated_at','invalid_reason'}<=evidence_columns:
            raise QualityNotReady('核验证据有效性迁移008尚未部署；旧断言不能作为当前有效证据展示')
        if 'corpus_record_state' not in present:
            raise QualityNotReady('全库质量审查迁移018尚未部署；历史核验状态不能冒充当前有效证据')
        data={'cutoff_at':cutoff,'schema':db.SCHEMA,'ready':True,'projection_mode':projection}
        state_sql='SELECT record_type,record_id,quality_status,reason_code,reason,decision_id FROM corpus_record_state'
        data['corpus_record_state']=conn.execute(state_sql+" WHERE record_type IN ('COMPANY','FUNDING_EVENT','LEGACY_SOURCE','LEGACY_EVIDENCE','EXTERNAL_SOURCE','EXTERNAL_EVIDENCE','LEGACY_FACT','ARTICLE')" if projection else state_sql).fetchall()
        for name in TABLES:
            if name=='verification_sources':
                data[name]=conn.execute('''SELECT id,run_id,url,canonical_url,title,publisher,published_at,
                    http_status,response_type,access_status,source_tier,independence_group,text_hash,accessed_at
                    FROM verification_sources''').fetchall()
            elif projection and name=='verification_claims':
                data[name]=conn.execute('''SELECT id,run_id,record_type,raw_record_id,field,raw_value,proposed_value,
                    subject_name,status,reason,evidence_count,decision_version,verified_at,created_at,updated_at,
                    true AS context_deferred FROM verification_claims''').fetchall()
            elif projection and name=='verification_searches':
                data[name]=conn.execute('''SELECT id,run_id,claim_id,job_id,query,provider,status,http_status,
                    response_type,evidence_hash,error,searched_at FROM verification_searches''').fetchall()
            else:data[name]=conn.execute('SELECT * FROM '+name).fetchall()
        for name in ('companies','funding_events','scope_members','scope_versions','history_coverage','monitor_runs',
                     'source_identity_observations','directory_articles','collection_channels','channel_host_holds','sources'):
            if projection and name=='companies':
                data[name]=conn.execute('SELECT id,name,created_at,NULL::jsonb AS data,true AS raw_context_deferred FROM companies').fetchall()
            elif projection and name=='funding_events':
                data[name]=conn.execute('''SELECT id,event_key,company_name,round,amount_original,currency,
                    evidence_group,verification_status,created_at,NULL::jsonb AS data,true AS raw_context_deferred FROM funding_events''').fetchall()
            else:data[name]=conn.execute('SELECT * FROM '+name).fetchall()
        data['articles']=conn.execute('''SELECT id,url,title,source_kind,integrity_status,analysis_allowed,
            published_at,version,duplicate_of,collected_at,last_checked_at FROM articles''').fetchall() if projection else conn.execute('''SELECT id,url,title,source_kind,integrity_status,analysis_allowed,
            published_at,version,duplicate_of,collected_at,last_checked_at,document->'metadata' AS metadata FROM articles''').fetchall()
        data['facts']=conn.execute('''SELECT id,article_id,article_version,track,category,field,entity_name,
            value,quote,paragraph_id,verification_status,active,evidence_group FROM facts''').fetchall()
        data['jobs']=conn.execute('''SELECT id,kind,source_id,status,business_state,channel_id,blocked_state,
            blocked_condition,error,attempts,network_attempts,paused,jsonb_build_object('account_id',payload->'account_id','month',payload->'month') AS payload,
            CASE WHEN kind IN ('scope_incremental','history_backfill','weread_list') AND network_attempts>0 AND channel_id IN ('weread','authorized_api','authorized_rss') THEN result
            ELSE jsonb_build_object('collection_status',result->'collection_status','channel_state',result->'channel_state','reason',result->'reason') END AS result,created_at,updated_at FROM jobs''').fetchall() if projection else conn.execute('''SELECT id,kind,source_id,status,business_state,channel_id,blocked_state,
            blocked_condition,error,attempts,network_attempts,paused,payload,result,created_at,updated_at FROM jobs''').fetchall()
        data['account_request_batches']=conn.execute('''SELECT id,account_id,provider,status,observed_at,
            response->'request_sent' AS request_sent,response->>'category' AS category
            FROM directory_batches''').fetchall()
    return data


def _snapshot():
    """Unmodified full historical audit read, including original claim contexts."""
    return _read_snapshot(projection=False)


def _projection_snapshot():
    """Same row denominators and evidence fields; defer bulky original contexts."""
    return _read_snapshot(projection=True)


def _entity_snapshot(company_ids=None, detail=False):
    """Read only the requested companies and their evidence, in one bounded snapshot.

    Filtering by status/name still happens after the unchanged evidence projection:
    historical VERIFIED flags must never be used as an SQL eligibility shortcut.
    """
    with db.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL lock_timeout='3s'")
        conn.execute("SET LOCAL statement_timeout='15s'")
        conn.execute("SET LOCAL transaction_timeout='45s'")
        cutoff=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at']
        required=set(TABLES)-{'verified_funding_events'}
        present={r['tablename'] for r in conn.execute(
            'SELECT tablename FROM pg_tables WHERE schemaname=%s',(db.SCHEMA,)).fetchall()}
        if not required <= present:
            raise QualityNotReady('数据质量核验层尚未部署，缺少数据库迁移007；不能将未部署显示为零核验结果')
        if 'corpus_record_state' not in present:
            raise QualityNotReady('全库质量审查迁移018尚未部署；历史核验状态不能冒充当前有效证据')
        columns=conn.execute("""SELECT table_name,column_name FROM information_schema.columns
            WHERE table_schema=%s AND table_name IN ('verification_evidence','verification_sources')""",
            (db.SCHEMA,)).fetchall()
        evidence_columns={r['column_name'] for r in columns if r['table_name']=='verification_evidence'}
        if not {'validity_status','validated_by','validated_at','invalid_reason'} <= evidence_columns:
            raise QualityNotReady('核验证据有效性迁移008尚未部署；旧断言不能作为当前有效证据展示')
        source_columns={r['column_name'] for r in columns if r['table_name']=='verification_sources'}
        data={name:[] for name in TABLES}
        data.update(cutoff_at=cutoff,schema=db.SCHEMA,ready=True,projection_mode=not detail,
                    facts=[],corpus_record_state=[])
        # Keep campaign ancestry intact, including runs with no selected company.
        data['quality_runs']=conn.execute('SELECT * FROM quality_runs').fetchall()
        raw='data,false AS raw_context_deferred' if detail else 'NULL::jsonb AS data,true AS raw_context_deferred'
        sql='SELECT id,name,created_at,'+raw+' FROM companies'
        args=()
        if company_ids is not None:
            sql+=' WHERE id=ANY(%s)';args=(list(dict.fromkeys(company_ids)),)
        data['companies']=conn.execute(sql,args).fetchall()
        ids=[r['id'] for r in data['companies']]
        if not ids:
            return data
        data['entity_assessments']=conn.execute(
            'SELECT * FROM entity_assessments WHERE raw_company_id=ANY(%s)',(ids,)).fetchall()
        context='context,false AS context_deferred' if detail else 'true AS context_deferred'
        data['verification_claims']=conn.execute("""SELECT id,run_id,record_type,raw_record_id,field,
            raw_value,proposed_value,subject_name,status,reason,evidence_count,decision_version,
            verified_at,created_at,updated_at,"""+context+""" FROM verification_claims
            WHERE record_type='company' AND raw_record_id=ANY(%s)""",(ids,)).fetchall()
        claim_ids=[r['id'] for r in data['verification_claims']]
        if claim_ids:
            for name in ('verification_evidence','verification_decisions'):
                data[name]=conn.execute('SELECT * FROM '+name+' WHERE claim_id=ANY(%s)',(claim_ids,)).fetchall()
            data['verification_searches']=conn.execute("""SELECT id,run_id,claim_id,job_id,query,provider,
                status,http_status,response_type,evidence_hash,error,searched_at FROM verification_searches
                WHERE claim_id=ANY(%s)""",(claim_ids,)).fetchall()
        source_ids=list({r['source_id'] for r in data['verification_evidence']})
        if source_ids:
            external=',external_source_id' if 'external_source_id' in source_columns else ''
            data['verification_sources']=conn.execute("""SELECT id,run_id,url,canonical_url,title,publisher,
                published_at,http_status,response_type,access_status,source_tier,independence_group,
                text_hash,accessed_at"""+external+' FROM verification_sources WHERE id=ANY(%s)',(source_ids,)).fetchall()
        trusted_ids=list({r['verified_entity_id'] for r in data['entity_assessments'] if r.get('verified_entity_id')})
        if trusted_ids:
            data['verified_entities']=conn.execute('SELECT * FROM verified_entities WHERE id=ANY(%s)',(trusted_ids,)).fetchall()
        for name in ('quality_corrections','human_review_tasks'):
            data[name]=conn.execute('SELECT * FROM '+name+" WHERE record_type='company' AND raw_record_id=ANY(%s)",(ids,)).fetchall()
        if detail:
            names=list({r['name'] for r in data['companies']})
            data['facts']=conn.execute("""SELECT id,article_id,article_version,track,category,field,entity_name,
                value,quote,paragraph_id,verification_status,active,evidence_group FROM facts
                WHERE entity_name=ANY(%s)""",(names,)).fetchall()
        # Both same-ID and explicit cross-generation vetoes remain applicable.
        pairs={('COMPANY',rid) for rid in ids}
        for row in data['verification_evidence']:
            pairs.add(('LEGACY_EVIDENCE',row['id']))
            pairs.add(('EXTERNAL_EVIDENCE',row.get('external_evidence_id') or row['id']))
        for row in data['verification_sources']:
            pairs.add(('LEGACY_SOURCE',row['id']))
            pairs.add(('EXTERNAL_SOURCE',row.get('external_source_id') or row['id']))
        pairs.update(('LEGACY_FACT',row['id']) for row in data['facts'])
        kinds,record_ids=map(list,zip(*sorted(pairs)))
        data['corpus_record_state']=conn.execute("""SELECT s.record_type,s.record_id,s.quality_status,
            s.reason_code,s.reason,s.decision_id FROM corpus_record_state s
            JOIN unnest(%s::text[],%s::text[]) AS wanted(record_type,record_id)
              ON s.record_type=wanted.record_type AND s.record_id=wanted.record_id""",(kinds,record_ids)).fetchall()
    return data


def _load_detail_context(row,raw_table):
    if raw_table not in ('companies','funding_events'):raise ValueError('Invalid raw detail table')
    with db.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        raw=conn.execute('SELECT data FROM '+raw_table+' WHERE id=%s',(row['id'],)).fetchone()
        key='raw_data' if raw_table=='companies' else 'raw_description'
        row[key]=raw['data'] if raw else None
        row[key+'_deferred']=False
        ids=[claim['id'] for claim in row['claims']]
        contexts={item['id']:item['context'] for item in conn.execute('SELECT id,context FROM verification_claims WHERE id=ANY(%s)',(ids,)).fetchall()} if ids else {}
        for claim in row['claims']:
            claim['context']=contexts.get(claim['id'])
            claim['context_deferred']=False
    return row


def _latest_run(data):
    newest=max(data['quality_runs'],key=lambda r:r['started_at'],default=None)
    if not newest:return None
    by_id={r['id']:r for r in data['quality_runs']};root=newest;seen=set()
    while root['id'] not in seen:
        seen.add(root['id']);params=root.get('parameters') or {}
        parent=params.get('root_run_id') or params.get('parent_run_id')
        if not parent or parent==root['id'] or parent not in by_id:break
        root=by_id[parent]
    ids={root['id']}
    for _ in range(len(by_id)):
        previous=len(ids)
        for row in data['quality_runs']:
            p=row.get('parameters') or {}
            if p.get('root_run_id') in ids or p.get('parent_run_id') in ids:ids.add(row['id'])
        if previous==len(ids):break
    latest=max((by_id[key] for key in ids),key=lambda r:r['started_at'])
    return {**root,'campaign_run_ids':sorted(ids),'latest_run_id':latest['id'],
            'latest_run_status':latest.get('status'),'latest_window_end':latest.get('window_end') or root.get('window_end')}


def _in_run(rows,run):return [r for r in rows if not run or r.get('run_id') in run.get('campaign_run_ids',[run['id']])]


def _page(rows,limit=100,offset=0):
    limit=max(1,min(int(limit),1000));offset=max(0,int(offset))
    return {'items':rows[offset:offset+limit],'total':len(rows),'limit':limit,'offset':offset,
            'has_more':offset+limit<len(rows)}


def _metric(numerator,denominator,basis):
    return {'numerator':numerator,'denominator':denominator,
            'ratio':numerator/denominator if denominator else None,'basis':basis}


def _corpus_quality(data,kind,record_id):
    index=data.get('_corpus_quality_index')
    if index is None:
        index={(r['record_type'],r['record_id']):r for r in data.get('corpus_record_state',[])}
        data['_corpus_quality_index']=index
    state=index.get((kind,record_id))
    return {**(state or {'record_type':kind,'record_id':record_id,'quality_status':'NOT_REVIEWED',
            'reason_code':'NOT_REVIEWED','reason':'尚未通过本轮全库质量审查'}),
            'eligible':bool(state and state['quality_status']=='ACTIVE')}


def _effective_status(historical,quality,supported):
    if quality['quality_status'] in ('REMOVED','QUARANTINED'):
        return quality['quality_status']
    if historical in ('VERIFIED','CORROBORATED','PARTIALLY_VERIFIED') and (not quality['eligible'] or not supported):
        return 'UNVERIFIED'
    return historical


def _latest_claim_rows(data,run=None):
    key=tuple(sorted(run.get('campaign_run_ids',[run['id']]))) if run else ()
    cache=data.setdefault('_latest_claim_cache',{})
    if key not in cache:
        latest={}
        for row in sorted(_in_run(data['verification_claims'],run),key=lambda r:str(r.get('created_at') or r.get('updated_at') or '')):
            latest[(row['record_type'],row['raw_record_id'],row['field'])]=row
        cache[key]=list(latest.values())
    return cache[key]


def _owner_rows(data,table,record_type,raw_id,run=None):
    """Index one immutable request snapshot; keep campaign, order and latest-field rules."""
    campaign=tuple(sorted(run.get('campaign_run_ids',[run['id']]))) if run else ()
    key=(table,campaign)
    indexes=data.setdefault('_owner_row_indexes',{})
    if key not in indexes:
        rows=_latest_claim_rows(data,run) if table=='verification_claims' else _in_run(data[table],run)
        grouped=defaultdict(list)
        for row in rows:
            grouped[(row['record_type'],row['raw_record_id'])].append(row)
        indexes[key]=grouped
    return indexes[key].get((record_type,raw_id),[])


def _claims(data,record_type,raw_id,run=None):
    # Every current view is a copy: historical claim/decision/evidence rows remain intact.
    claims=[dict(row) for row in _owner_rows(data,'verification_claims',record_type,raw_id,run)]
    indexes=data.get('_evidence_projection_indexes')
    if indexes is None:
        indexes={'sources':{r['id']:r for r in data['verification_sources']},'decisions':defaultdict(list),
                 'evidence':defaultdict(list),'searches':defaultdict(list)}
        for key,table in [('decisions','verification_decisions'),('evidence','verification_evidence'),('searches','verification_searches')]:
            for item in data[table]:indexes[key][item.get('claim_id')].append(item)
        data['_evidence_projection_indexes']=indexes
    owner_type={'company':'COMPANY','funding':'FUNDING_EVENT'}.get(record_type,record_type.upper())
    owner_quality=_corpus_quality(data,owner_type,raw_id)
    state_index=data['_corpus_quality_index']
    for claim in claims:
        claim['historical_status']=claim['status']
        claim['corpus_quality']=dict(owner_quality)
        claim['decisions']=sorted(indexes['decisions'][claim['id']],key=lambda d:d['version'],reverse=True)
        current=next((d for d in claim['decisions'] if d['version']==claim.get('decision_version')),None)
        claim['historical_current_decision']=current
        policy=(current or {}).get('agent_version')
        all_evidence=[]
        for original in indexes['evidence'][claim['id']]:
            source=indexes['sources'].get(original['source_id'])
            eq=_corpus_quality(data,'LEGACY_EVIDENCE',original['id'])
            sq=_corpus_quality(data,'LEGACY_SOURCE',original['source_id'])
            checks=[eq,sq]
            # Respect direct cross-generation identifiers when an external record is linked.
            for kind,rid in [('EXTERNAL_EVIDENCE',original.get('external_evidence_id') or original['id']),
                             ('EXTERNAL_SOURCE',(source or {}).get('external_source_id') or original['source_id'])]:
                if (kind,rid) in state_index:checks.append(_corpus_quality(data,kind,rid))
            eligible=bool(owner_quality['eligible'] and source and policy and original.get('validity_status')=='ACTIVE'
                          and original.get('validated_by')==policy and all(q['eligible'] for q in checks))
            all_evidence.append({**original,'source':{**source,'corpus_quality':sq} if source else None,
                                 'corpus_quality':{**eq,'eligible':eligible,'checks':checks},'formal_evidence':eligible})
        claim['evidence']=[e for e in all_evidence if e['formal_evidence']]
        claim['historical_evidence']=[e for e in all_evidence if not e['formal_evidence']]
        claim['evidence_policy_version']=policy
        supported=any(e.get('relation')=='SUPPORTS' for e in claim['evidence'])
        claim['status']=_effective_status(claim['historical_status'],owner_quality,supported)
        claim['status_reason']=(owner_quality['reason'] if not owner_quality['eligible'] else
            '当前正式证据不足；有效状态降级不表示历史事实已被证伪' if claim['status']!=claim['historical_status'] else '')
        claim['current_decision']=({**current,'historical_status':current.get('status',claim['historical_status']),
                                   'status':claim['status'],'corpus_quality':dict(owner_quality)} if current else None)
        claim['searches']=[{k:v for k,v in search.items() if k!='results'} for search in indexes['searches'][claim['id']]]
    return claims


def _entities(data):
    run=_latest_run(data);assessments={a['raw_company_id']:a for a in sorted(_in_run(data['entity_assessments'],run),key=lambda r:str(r.get('created_at') or r.get('updated_at') or ''))}
    trusted={a['id']:a for a in data['verified_entities']};result=[]
    for company in data['companies']:
        a=assessments.get(company['id']);claims=_claims(data,'company',company['id'],run)
        evidence={e['id']:e for c in claims for e in c['evidence']}
        external=[e for e in evidence.values() if e.get('independent_external')]
        quality=_corpus_quality(data,'COMPANY',company['id'])
        historical_status=(a or {}).get('status','NOT_REVIEWED')
        historical_identity=(a or {}).get('identity_status','NOT_REVIEWED')
        status=_effective_status(historical_status,quality,any(c['status']=='VERIFIED' for c in claims))
        identity_status=_effective_status(historical_identity,quality,any(c['field']=='identity' and c['status']=='VERIFIED' for c in claims))
        historical_linked=trusted.get((a or {}).get('verified_entity_id'))
        linked=historical_linked if identity_status=='VERIFIED' else None
        reviews=list(_owner_rows(data,'human_review_tasks','company',company['id'],run))
        corrections=list(_owner_rows(data,'quality_corrections','company',company['id'],run))
        local=(a or {}).get('assessment') or {}
        local_status=local.get('status','NOT_REVIEWED')
        result.append({'id':company['id'],'raw_company_id':company['id'],'raw_name':company['name'],
            'normalized_name':'' if local_status=='INVALID_CANDIDATE' else (a or {}).get('normalized_name') or '',
            'local_assessment_status':local_status,
            'canonical_name':(linked or {}).get('canonical_name'),'entity_type':(a or {}).get('entity_type'),
            'status':status,'identity_status':identity_status,
            'historical_status':historical_status,'historical_identity_status':historical_identity,
            'corpus_quality':quality,'status_reason':quality['reason'] if not quality['eligible'] else
                '当前正式证据不足；有效状态降级不表示历史事实被证伪' if status!=historical_status or identity_status!=historical_identity else '当前正式核验证据支持',
            'historical_trusted_entity':historical_linked,
            'ai_relevance':(a or {}).get('ai_relevance','UNKNOWN'),'website':(linked or {}).get('website'),
            'last_verified_at':(a or {}).get('last_verified_at') if identity_status=='VERIFIED' else None,
            'historical_last_verified_at':(a or {}).get('last_verified_at'),'review_status':(a or {}).get('review_status','NOT_REVIEWED'),
            'last_attempted_at':local.get('last_check',{}).get('attempted_at'),
            'source_count':len({e['source_id'] for e in evidence.values()}),
            'independent_source_count':len({e['independence_group'] for e in external}),
            'assessment':a,'trusted_entity':linked,'claims':claims,'reviews':reviews,
            'conflicts':[c for c in claims if c['status']=='CONFLICT'],'corrections':corrections,
            'raw_data':company['data'],'raw_data_deferred':company.get('raw_context_deferred',False)})
    return sorted(result,key=lambda r:(r['status']=='VERIFIED',r['raw_name'].casefold()))


def entities(status='',q='',limit=100,offset=0,company_ids=None):
    data=_entity_snapshot(company_ids=company_ids);rows=_entities(data)
    if status:rows=[r for r in rows if r['status']==status or r['identity_status']==status or r['local_assessment_status']==status]
    if q:
        needle=q.casefold();rows=[r for r in rows if any(needle in str(r.get(k) or '').casefold() for k in ('raw_name','normalized_name','canonical_name','entity_type'))]
    return sanitize({**_page(rows,limit,offset),'cutoff_at':data['cutoff_at'],'run':_latest_run(data)})


def entity_detail(company_id):
    data=_entity_snapshot(company_ids=[company_id],detail=True);row=next((r for r in _entities(data) if r['id']==company_id),None)
    if not row:raise LookupError('原始候选企业不存在')
    row['raw_facts']=[{**f,'corpus_quality':_corpus_quality(data,'LEGACY_FACT',f['id'])} for f in data['facts'] if f['entity_name']==row['raw_name']]
    return sanitize({**row,'cutoff_at':data['cutoff_at']})


def _funding(data):
    run=_latest_run(data);projections={r['raw_funding_event_id']:r for r in sorted(_in_run(data['verified_funding_events'],run),key=lambda r:str(r.get('updated_at') or ''))}
    trusted={r['id']:r for r in data['verified_entities']};rows=[]
    for raw in data['funding_events']:
        projected=projections.get(raw['id']);claims=_claims(data,'funding',raw['id'],run)
        evidence={e['id']:e for c in claims for e in c['evidence']}
        quality=_corpus_quality(data,'FUNDING_EVENT',raw['id'])
        historical_status=(projected or {}).get('status') or ('CONFLICT' if any(c['status']=='CONFLICT' for c in claims) else 'UNVERIFIED')
        historical_fields=(projected or {}).get('field_statuses',{})
        by_field={c['field']:c for c in claims}
        field_statuses={field:_effective_status(value,quality,by_field.get(field,{}).get('status')=='VERIFIED') for field,value in historical_fields.items()}
        status=_effective_status(historical_status,quality,any(c['status']=='VERIFIED' for c in claims))
        if status=='VERIFIED' and any(value!='VERIFIED' for value in field_statuses.values()):status='PARTIALLY_VERIFIED' if any(value=='VERIFIED' for value in field_statuses.values()) else 'UNVERIFIED'
        historical_entity=trusted.get((projected or {}).get('verified_entity_id'))
        entity=historical_entity if quality['eligible'] and status in ('VERIFIED','PARTIALLY_VERIFIED') else None
        rows.append({'id':raw['id'],'raw_funding_event_id':raw['id'],'raw_company_name':raw['company_name'],
            'raw_description':raw['data'],'raw_description_deferred':raw.get('raw_context_deferred',False),'raw_fields':{'round':raw['round'],'amount_original':raw['amount_original'],'currency':raw['currency']},
            'status':status,'historical_status':historical_status,'corpus_quality':quality,
            'status_reason':quality['reason'] if not quality['eligible'] else
                '当前正式证据不足；有效状态降级不表示历史事实被证伪' if status!=historical_status else '当前正式核验证据支持',
            'historical_entity':historical_entity,'historical_field_statuses':dict(historical_fields),
            'fields':(projected or {}).get('fields',{}),'field_statuses':field_statuses,
            'entity':entity,'claims':claims,'source_count':len({e['source_id'] for e in evidence.values()}),
            'independent_source_count':len({e['independence_group'] for e in evidence.values() if e.get('independent_external')}),
            'last_verified_at':(projected or {}).get('updated_at') if status=='VERIFIED' else None,
            'historical_last_verified_at':(projected or {}).get('updated_at') if historical_status=='VERIFIED' else None,
            'last_processed_at':(projected or {}).get('updated_at'),
            'last_attempted_at':max((s['searched_at'] for c in claims for s in c['searches']),default=None),
            'event_fingerprint':(projected or {}).get('event_fingerprint'),
            'raw_group_refs':(projected or {}).get('raw_group_refs',[]),
            'conflicts':[c for c in claims if c['status']=='CONFLICT'],
            'corrections':list(_owner_rows(data,'quality_corrections','funding',raw['id'],run)),
            'reviews':list(_owner_rows(data,'human_review_tasks','funding',raw['id'],run))})
    return sorted(rows,key=lambda r:(r['raw_company_name'].casefold(),r['id']))


def funding_detail(event_id):
    data=_projection_snapshot();row=next((item for item in _funding(data) if item['id']==event_id),None)
    if not row:raise LookupError('原始融资候选不存在')
    if data.get('projection_mode'):_load_detail_context(row,'funding_events')
    return sanitize({**row,'cutoff_at':data['cutoff_at']})


def _unique_verified_funding(rows):
    grouped={};result=[]
    for row in rows:
        if row['status']!='VERIFIED':continue
        key=row.get('event_fingerprint') or 'raw:'+row['id']
        if key not in grouped:
            grouped[key]={**row,'raw_records':[]};result.append(grouped[key])
        target=grouped[key]
        target['raw_records'].append({'id':row['id'],'raw_company_name':row['raw_company_name'],
            'raw_description':row['raw_description'],'raw_fields':row['raw_fields']})
        if target['id']!=row['id']:target['claims']=target['claims']+row['claims']
    return result


def funding(status='VERIFIED',q='',limit=100,offset=0):
    data=_projection_snapshot();rows=_funding(data)
    if status=='VERIFIED':rows=_unique_verified_funding(rows)
    elif status=='RAW':rows=[r for r in rows if r['status']!='VERIFIED']
    elif status=='CONFLICT':rows=[r for r in rows if r['conflicts']]
    elif status and status!='ALL':rows=[r for r in rows if r['status']==status]
    if q:rows=[r for r in rows if q.casefold() in (r['raw_company_name']+' '+str(r['fields'])).casefold()]
    return sanitize({**_page(rows,limit,offset),'cutoff_at':data['cutoff_at'],'run':_latest_run(data),
                     'default_separation':'VERIFIED only; raw or partial candidates require explicit ALL selection'})


def accounts(limit=100,offset=0,q=''):
    data=_projection_snapshot();rows=_accounts(data)
    if q:rows=[r for r in rows if q.casefold() in str(r).casefold()]
    return sanitize({**_page(rows,limit,offset),'cutoff_at':data['cutoff_at']})


def _accounts(data):
    # Build account/source relations once, preserving original row order and OR semantics.
    observations_by_member=defaultdict(list);directories_by_member=defaultdict(list)
    jobs_by_member=defaultdict(list);jobs_by_source=defaultdict(list);batches_by_member=defaultdict(list)
    for item in data['source_identity_observations']:observations_by_member[item['member_id']].append(item)
    for item in data['directory_articles']:directories_by_member[item['account_id']].append(item)
    for position,job in enumerate(data['jobs']):
        if job['kind'] in ('scope_incremental','history_backfill','weread_list') and job['network_attempts']>0 and job['channel_id'] in ('weread','authorized_api','authorized_rss'):
            jobs_by_member[job['payload'].get('account_id')].append((position,job))
            if job['source_id']:jobs_by_source[job['source_id']].append((position,job))
    for item in data.get('account_request_batches',[]):
        if item['request_sent'] is True and item['provider'] in ('weread_authenticated','authorized_api','authorized_rss'):
            batches_by_member[item['account_id']].append(item)
    configured_members={r['scope_member_id'] for r in data['monitor_runs']}
    rows=[]
    for member in data['scope_members']:
        observations=sorted(observations_by_member[member['id']],key=lambda o:o['observed_at'])
        actual_identity=[o for o in observations if o['request_sent']]
        checked_pairs=dict(jobs_by_member[member['id']])
        if member.get('source_id'):checked_pairs.update(jobs_by_source[member['source_id']])
        checked=[job for _,job in sorted(checked_pairs.items())]
        request_batches=batches_by_member[member['id']]
        configured=member['id'] in configured_members
        directories=directories_by_member[member['id']]
        wechat=[d for d in directories if d['acquisition_channel'] not in ('official_snapshot','public_url') and d['raw_metadata'].get('source_kind')!='official']
        last=max(checked,key=lambda j:j['updated_at'],default=None)
        last_batch=max(request_batches,key=lambda b:b['observed_at'],default=None)
        batch_newer=bool(last_batch and (not last or last_batch['observed_at']>last['updated_at']))
        rows.append({'id':member['id'],'subject':member['subject'],'account_name':member['account_name'],'stable_id':member['stable_id'],
            'identity_status':member['identity_status'],'identity_corroborated':any(o['state']=='CORROBORATED_EXISTING_IDENTITY' for o in observations),
            'official_url':member['official_url'],'aliases':member['aliases'],'identity_evidence':member['identity_evidence'],
            'monitor_configured':configured,'actual_account_check_executed':bool(checked or request_batches),
            'last_actual_check_at':last_batch['observed_at'] if batch_newer else last['updated_at'] if last else None,
            'last_actual_check_status':last_batch['status'] if batch_newer else last['status'] if last else None,
            'last_actual_check_result':last['result'] if last else None,
            'last_identity_request_at':max((o['observed_at'] for o in actual_identity),default=None),
            'known_directory_entries':len(wechat),'official_supplement_entries':len(directories)-len(wechat),
            'text_complete_known_entries':sum(d['content_status'] in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL') for d in wechat),
            'full_verified_known_entries':sum(d['content_status']=='FULL_VERIFIED' for d in wechat),
            'title_or_summary_entries':sum(d['content_status'] in ('TITLE_ONLY','PARTIAL_CONTENT') for d in wechat),
            'history_capability':member['history_capability'],'blocking_reason':member['blocking_reason'],
            'identity_observations':observations[-5:],'account_request_observations':request_batches[-3:]})
    return rows


def _month_rows(data):
    members={r['id']:r for r in data['scope_members']};rows=[]
    directories=defaultdict(list);jobs=defaultdict(list)
    for entry in data['directory_articles']:
        published=entry.get('published_at')
        if published:directories[(entry['account_id'],published.astimezone(BJ).strftime('%Y-%m'))].append(entry)
    for job in data['jobs']:
        if job['kind']=='history_month':jobs[(job['payload'].get('account_id'),job['payload'].get('month'))].append(job)
    for month in data['history_coverage']:
        member=members.get(month['account_id'],{});candidates=[d for d in directories[(month['account_id'],month['month'])]
            if month['range_start']<=d['published_at']<month['range_end']]
        monthly_jobs=jobs[(month['account_id'],month['month'])]
        rows.append({**month,'subject':member.get('subject'),'account_name':member.get('account_name'),
            'actual_month_network_attempts':sum(j['network_attempts'] for j in monthly_jobs),
            'local_month_task_claimed':any(j['attempts']>0 for j in monthly_jobs),
            'known_entries':len(candidates),'text_complete_known':sum(d['content_status'] in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL') for d in candidates),
            'official_supplement_known':sum(d['acquisition_channel'] in ('official_snapshot','public_url') or d['raw_metadata'].get('source_kind')=='official' for d in candidates),
            'summary_or_title_known':sum(d['content_status'] in ('TITLE_ONLY','PARTIAL_CONTENT') for d in candidates),
            'unreadable_known':sum(d['content_status']=='ACCESS_RESTRICTED' for d in candidates),
            'next_strategy':'先解决实际账号身份/授权；保留原游标补查' if month['status']=='RESTRICTED' else '继续合法目录发现；未知总量不作完整覆盖声明'})
    return rows


def _requested_month_rows(data):
    run=_latest_run(data)
    if not run or not run.get('window_start') or not run.get('latest_window_end'):return _month_rows(data)
    start=run['window_start'].astimezone(BJ);end=run['latest_window_end'].astimezone(BJ)
    frozen={(r['account_id'],r['month']):r for r in _month_rows(data)}
    directories=defaultdict(list)
    for entry in data['directory_articles']:
        if entry.get('published_at'):
            directories[(entry['account_id'],entry['published_at'].astimezone(BJ).strftime('%Y-%m'))].append(entry)
    rows=[];cursor=start.replace(day=1,hour=0,minute=0,second=0,microsecond=0)
    while cursor<end:
        following=cursor.replace(year=cursor.year+(cursor.month==12),month=cursor.month%12+1)
        key=cursor.strftime('%Y-%m');lower=max(start,cursor);upper=min(end,following)
        for member in data['scope_members']:
            old=frozen.get((member['id'],key));extended=not old or old['range_start']>lower or old['range_end']<upper
            candidates=[d for d in directories[(member['id'],key)] if lower<=d['published_at']<upper]
            rows.append({**(old or {}),'id':(old or {}).get('id') or 'requested:'+member['id']+':'+key,
                'account_id':member['id'],'subject':member['subject'],'account_name':member['account_name'],'month':key,
                'frozen_range_start':(old or {}).get('range_start'),'frozen_range_end':(old or {}).get('range_end'),
                'frozen_status':(old or {}).get('status'),'range_start':lower,'range_end':upper,
                'status':'TOTAL_UNKNOWN' if extended else old['status'],
                'published_total':old.get('published_total') if old and old['range_start']==lower and old['range_end']==upper else None,
                'window_extended_beyond_frozen':extended,'actual_month_network_attempts':(old or {}).get('actual_month_network_attempts',0),
                'local_month_task_claimed':(old or {}).get('local_month_task_claimed',False),
                'known_entries':len(candidates),'text_complete_known':sum(d['content_status'] in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL') for d in candidates),
                'official_supplement_known':sum(d['acquisition_channel'] in ('official_snapshot','public_url') or d['raw_metadata'].get('source_kind')=='official' for d in candidates),
                'summary_or_title_known':sum(d['content_status'] in ('TITLE_ONLY','PARTIAL_CONTENT') for d in candidates),
                'unreadable_known':sum(d['content_status']=='ACCESS_RESTRICTED' for d in candidates),
                'next_strategy':'原冻结范围未覆盖此增量区间；继续合法增量检查，不能继承旧完整状态' if extended else old['next_strategy'],
                'blocking_reason':(old or {}).get('blocking_reason') or member.get('blocking_reason','')})
        cursor=following
    return rows


def months(limit=100,offset=0,q=''):
    data=_projection_snapshot();rows=_requested_month_rows(data);requested_total=len(rows)
    if q:rows=[r for r in rows if q.casefold() in str(r).casefold()]
    return sanitize({**_page(rows,limit,offset),'cutoff_at':data['cutoff_at'],
        'review_window':_latest_run(data),'frozen_windows_unchanged':True,
        'frozen_total':len(data['history_coverage']),'requested_total':requested_total,
        'note':'原冻结月份与新核验窗口分别记录；本地月份台账完成不等于发出了历史检索请求'})


def overview():
    data=_projection_snapshot();run=_latest_run(data);a=_accounts(data);e=_entities(data);f=_funding(data)
    visible=[r for r in data['articles'] if not r['duplicate_of'] and _corpus_quality(data,'ARTICLE',r['id'])['quality_status'] not in ('REMOVED','QUARANTINED')]
    current={r['id']:r for r in visible}
    activefacts=[r for r in data['facts'] if r['active'] and r['article_id'] in current and current[r['article_id']]['version']==r['article_version'] and _corpus_quality(data,'LEGACY_FACT',r['id'])['quality_status'] not in ('REMOVED','QUARANTINED')]
    claims=[claim for row in e+f for claim in row['claims']];reviews=_in_run(data['human_review_tasks'],run)
    corrections=_in_run(data['quality_corrections'],run)
    known_totals=[m for m in data['history_coverage'] if m['published_total'] is not None]
    full_months=sum(m['status']=='VERIFIABLE_COMPLETE' for m in data['history_coverage'])
    verified_entities=sum(r['identity_status']=='VERIFIED' for r in e)
    baseline_companies=set((run or {}).get('parameters',{}).get('raw_company_ids') or [r['id'] for r in e])
    baseline_funding=set((run or {}).get('parameters',{}).get('raw_funding_event_ids') or [r['id'] for r in f])
    baseline_entities=[r for r in e if r['id'] in baseline_companies]
    baseline_events=[r for r in f if r['id'] in baseline_funding]
    verified_entities=sum(r['identity_status']=='VERIFIED' for r in baseline_entities)
    fully_verified_funding=sum(r['status']=='VERIFIED' for r in baseline_events)
    metrics={
      'account_identity':_metric(sum(r['identity_corroborated'] for r in a),len(a),'冻结主体获本轮官网身份佐证；稳定标识历史记录不等于当前身份确认'),
      'historical_coverage':_metric(full_months,len(data['history_coverage']),'仅VERIFIABLE_COMPLETE月份；没有可验证发布总量时不推算文章检索召回率'),
      'text_reading':_metric(sum(r['analysis_allowed'] and r['integrity_status'] in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL') for r in visible),len(visible),'已入库唯一文章记录中的完整文字，不是账号全量发表文章'),
      'complete_media_reading':_metric(sum(r['analysis_allowed'] and r['integrity_status']=='FULL_VERIFIED' for r in visible),len(visible),'结构正文与已知媒体完整性；不表示事实独立核验'),
      'entity_identity':_metric(verified_entities,len(baseline_companies),'原全量批次冻结候选企业ID；增量目标单列，不能缩小原分母'),
      'funding_all_fields':_metric(fully_verified_funding,len(baseline_funding),'按原全量融资记录核验全部字段；增量目标单列，可信事件另按已证实事件指纹去重'),
    }
    return sanitize({'ready':True,'cutoff_at':data['cutoff_at'],'run':run,'metrics':metrics,
        'counts':{'frozen_members':len(a),'distinct_subjects':len({r['subject'] for r in a}),
          'stable_mapped':sum(bool(r['stable_id']) for r in a),'unmapped':sum(not r['stable_id'] for r in a),
          'months':len(data['history_coverage']),'known_total_months':len(known_totals),
          'articles_unique':len(visible),'articles_raw':len(data['articles']),'candidate_companies_raw':len(e),
          'campaign_company_baseline':len(baseline_companies),'campaign_funding_baseline':len(baseline_funding),
          'additional_company_targets':sum(r['id'] not in baseline_companies for r in e),
          'additional_funding_targets':sum(r['id'] not in baseline_funding for r in f),
          'active_current_facts':len(activefacts),'facts_all_versions':len(data['facts']),
          'funding_events_raw':len(f),'funding_verified_unique_events':len(_unique_verified_funding(f)),
          'entities_reviewed':sum(r['assessment'] is not None for r in e),
          'company_name_errors':sum(r['status'] in ('INVALID_CANDIDATE','REJECTED','NAME_ERROR') or r['local_assessment_status'] in ('INVALID_CANDIDATE','ROLE_MISMATCH') for r in e),
          'conflict_claims':sum(r['status']=='CONFLICT' for r in claims),'corrections_applied':sum(r['status'] in ('APPLIED','APPLIED_TO_TRUSTED_LAYER') for r in corrections),
          'trusted_fields_enriched':sum(r['status']=='ENRICHED_TRUSTED_FIELD' for r in corrections),
          'normalizations':sum(r['status']=='NORMALIZATION_ONLY' for r in corrections),
          'corrections_superseded':sum(r['status'].startswith('SUPERSEDED') for r in corrections),
          'corrections_retracted':sum(r['status'].startswith('RETRACTED') for r in corrections),
          'corrections_proposed':sum(r['status'] not in ('APPLIED','APPLIED_TO_TRUSTED_LAYER','ENRICHED_TRUSTED_FIELD','NORMALIZATION_ONLY') and not r['status'].startswith(('SUPERSEDED','RETRACTED')) for r in corrections),
          'human_review_open':sum(r['status']=='OPEN' for r in reviews),
          'actual_account_checks':sum(r['actual_account_check_executed'] for r in a),
          'configured_account_monitors':sum(r['monitor_configured'] for r in a)},
        'claim_states':dict(Counter(r['status'] for r in claims)),
        'collection_restrictions':dict(Counter((j['blocked_state'] or j['status']) for j in data['jobs'] if j['status'] in ('blocked','failed','auth_required','quota_exhausted','rate_limited','needs_login'))),
        'channels':data['collection_channels'],'scope_versions':[{k:r.get(k) for k in
            ('version_id','parent_version_id','version_kind','historical_start','historical_end','incremental_start','frozen_at')}
            for r in data['scope_versions']],
        'publication_total':None,'publication_total_reason':'授权目录与搜索索引没有证明账号全量发表总量，不能推算全量召回率',
        'denominator_note':'主体、账号、账号月份、任务、文章、候选企业、事实与事件具有不同分母，页面旧数字不是验收基准'})


def _ledger(name,limit=100,offset=0,status=''):
    data=_projection_snapshot();run=_latest_run(data);rows=data[name] if name=='quality_runs' else _in_run(data[name],run)
    if status:rows=[r for r in rows if r['status']==status]
    rows=sorted(rows,key=lambda r:str(r.get('corrected_at') or r.get('updated_at') or r.get('started_at') or r.get('created_at')),reverse=True)
    return sanitize({**_page(rows,limit,offset),'cutoff_at':data['cutoff_at'],'run':run})


def reviews(limit=100,offset=0,status=''):return _ledger('human_review_tasks',limit,offset,status)
def corrections(limit=100,offset=0,status=''):return _ledger('quality_corrections',limit,offset,status)
def runs(limit=100,offset=0):return _ledger('quality_runs',limit,offset)


def export_report(kind):
    """One bounded JSON delivery, retaining raw and trusted distinctions."""
    if kind=='diagnosis':return overview()
    data=_snapshot();run=_latest_run(data)
    builders={'entities':_entities,'funding':_funding,'accounts':_accounts,'months':_requested_month_rows,'frozen_months':_month_rows}
    if kind in builders:rows=builders[kind](data)
    elif kind in ('corrections','reviews'):
        rows=_in_run(data['quality_corrections' if kind=='corrections' else 'human_review_tasks'],run)
    else:raise ValueError('未知核验导出类别')
    return sanitize({'kind':kind,'cutoff_at':data['cutoff_at'],'run':run,'items':rows,'total':len(rows),
                     'raw_records_preserved':True,'delivery_status':'PARTIAL_UNLESS_ALL_REQUIRED_EVIDENCE_EXISTS'})
