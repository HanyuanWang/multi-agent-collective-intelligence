"""Versioned entity/funding review with real searches and field-level evidence.

The legacy company, fact, funding and article rows are raw evidence. This agent
never overwrites them. Absence of a search result is insufficient evidence,
never a finding that a company or funding event is false.
"""
from __future__ import annotations
import hashlib,json,re
from datetime import datetime,timezone,timedelta
from pathlib import Path
from urllib.parse import urlsplit
from decimal import Decimal,InvalidOperation
import wi_db as db
import wi_verification_net as net

VERSION='verification-agent-1.3.1'
BJ=timezone(timedelta(hours=8))
MEDIA={'36kr.com','jiemian.com','cls.cn','chinaventure.com.cn','itjuzi.com','cyzone.cn','techcrunch.com','reuters.com'}
PRIMARY_PUBLISHERS={'hongshan.com','sequoiacap.com','lsvp.com','accel.com','greylock.com','qimingvc.com',
                    'openai.com','thinkingmachines.ai','orb.dev','orb.ai','tryorb.com'}
FUNDING=re.compile(r'融资|募资|funding|financing|\brais(?:ed|es|ing)\b|\bsecur(?:ed|es)\b|\bSeries\s+[A-Z]|种子轮|[A-F]轮',re.I)
ROUND=re.compile(r'Pre[- ]?[A-F](?:\+)?\s*轮|[A-F](?:\+)?\s*轮|天使轮|种子轮|战略轮|Series\s+[A-F](?:\+)?|pre[- ]seed|seed(?:\s+round)?',re.I)
MONEY=re.compile(r'(?:US\$|USD\s*|RMB\s*|CNY\s*|\$|€|£)?(?:近|约|超过|超|数|数十|几)?\s*\d+(?:[.,]\d+)*\s*(?:万亿|亿|千万|百万|万|billion|million|bn|[bm]\b)?\s*(?:美元|人民币|美金|元|USD|RMB|CNY|EUR|dollars)?',re.I)


def _json(value):return db.Jsonb(json.loads(json.dumps(value,ensure_ascii=False,default=str)))
def _key(value):return net.digest(value)
def _round(value):return re.sub(r'\s+|轮|round','',str(value or '').lower()).replace('series','').replace('种子','seed').replace('天使','angel')
def _name(value):return re.sub(r'[^\w\u4e00-\u9fff]','',str(value or '')).casefold()


def _assessment(name,contexts):
    try:
        from wi_entities import assess_entity
        return assess_entity(name,contexts=contexts)
    except ImportError:
        return {'raw_name':name,'normalized_name':name,'entity_type':'Other','status':'PENDING',
                'confidence':0,'reason':'实体规则模块尚未加载；不凭常识完成身份核验'}


def _contexts(name):
    return db.rows('''SELECT f.id AS fact_id,f.quote,f.field,f.value,f.article_id,f.article_version,
        f.document->>'source_url' AS source_url,a.url AS current_url,a.title,a.document->'links' AS links
        FROM cq_active_facts f JOIN articles a ON a.id=f.article_id AND a.version=f.article_version
        WHERE f.entity_name=%s AND f.active AND a.duplicate_of IS NULL
        AND NOT EXISTS(SELECT 1 FROM corpus_record_state q WHERE q.record_type='ARTICLE' AND q.record_id=a.id AND q.quality_status IN ('REMOVED','QUARANTINED'))
        ORDER BY f.extracted_at DESC LIMIT 20''',(name,))


def _quality_hold(record_type,record_id,include_unreviewed=False):
    kind={'company':'COMPANY','funding':'FUNDING_EVENT'}.get(record_type,record_type)
    state=db.one('SELECT record_type,record_id,quality_status,reason_code,reason FROM corpus_record_state WHERE record_type=%s AND record_id=%s',(kind,record_id))
    if state and state['quality_status'] in ('REMOVED','QUARANTINED'):return state
    if include_unreviewed and (not state or state['quality_status']!='ACTIVE'):
        return state or {'record_type':kind,'record_id':record_id,'quality_status':'NOT_REVIEWED','reason_code':'NOT_REVIEWED','reason':'主体尚未通过本轮质量审查，先保留待复核'}
    return None


def _source_quality_blocked(source_id,evidence_id=None):
    pairs=[('LEGACY_SOURCE',source_id),('EXTERNAL_SOURCE',source_id)]
    if evidence_id:pairs += [('LEGACY_EVIDENCE',evidence_id),('EXTERNAL_EVIDENCE',evidence_id)]
    rows=db.rows("SELECT record_type,record_id FROM corpus_record_state WHERE record_id=ANY(%s) AND quality_status IN ('REMOVED','QUARANTINED')",(list({rid for _,rid in pairs if rid}),))
    return any((r['record_type'],r['record_id']) in pairs for r in rows)


def quarantine_quality_job(job,completed_claim_ids=()):
    """Local persistent hold; no channel changes, network requests, or new run."""
    p=job.get('payload') or {}
    if job.get('kind') not in ('quality_entity','quality_funding') and p.get('record_type') not in ('company','funding'):return None
    owners=db.rows('SELECT DISTINCT record_type,raw_record_id FROM verification_claims WHERE id=ANY(%s)',(p.get('claim_ids',[]),))
    if p.get('record_type') and p.get('raw_record_id'):
        owners.append({'record_type':p['record_type'],'raw_record_id':p['raw_record_id']})
    holds=[];seen=set()
    for owner in owners:
        pair=(owner['record_type'],owner['raw_record_id'])
        if pair in seen:continue
        seen.add(pair);hold=_quality_hold(*pair,include_unreviewed=True)
        if hold:holds.append(hold)
    if not holds:return None
    previous=((job.get('result') or {}).get('quality_checkpoint') or {})
    completed=list(dict.fromkeys(previous.get('completed_claim_ids',[])+list(completed_claim_ids)))
    claim_ids=list(p.get('claim_ids',[]))
    checkpoint={**previous,'schema':'quality-pause-v1','run_id':p.get('run_id'),
        'record_type':p.get('record_type'),'raw_record_id':p.get('raw_record_id'),
        'claim_ids':claim_ids,'completed_claim_ids':completed,
        'remaining_claim_ids':[cid for cid in claim_ids if cid not in completed],
        'prior_job_status':previous.get('prior_job_status',job.get('status')),
        'prior_blocked_state':previous.get('prior_blocked_state',job.get('blocked_state')),
        'paused_at':datetime.now(timezone.utc).isoformat(),'quality_holds':holds,
        'resume_condition':'完成主体质量复核、解除隔离并明确恢复此任务；原通道授权和额度限制仍有效'}
    code='QUARANTINED_QUALITY' if any(hold['quality_status'] in ('REMOVED','QUARANTINED') for hold in holds) else 'QUALITY_REVIEW_REQUIRED'
    result={'status':code,'delivery_status':'BLOCKED','business_state':'BLOCKED',
        'reason':'来源主体或融资事件被质量隔离或尚待质量复核；保留原主张和检查点，禁止继续联网或自动重试',
        'network_requests':0,'checkpoint_preserved':True,'quality_checkpoint':checkpoint}
    db.one("""UPDATE jobs SET paused=true,status='blocked',business_state='BLOCKED',
        blocked_state=%s,blocked_condition=%s,resume_after=NULL,
        result=result || %s,error=%s,worker_token=NULL,lease_until=NULL,updated_at=now()
        WHERE id=%s RETURNING id""",(code,checkpoint['resume_condition'],_json(result),result['reason'],job['id']))
    return result


def pause_quarantined_quality_jobs(limit=500):
    """Pause only existing nonterminal tasks whose own subject is quarantined."""
    jobs=db.rows("""SELECT j.id,j.kind,j.payload,j.status,j.blocked_state,
        jsonb_build_object('quality_checkpoint',j.result->'quality_checkpoint') AS result
        FROM jobs j LEFT JOIN corpus_record_state s ON s.record_id=j.payload->>'raw_record_id'
        AND s.record_type=CASE j.kind WHEN 'quality_entity' THEN 'COMPANY' WHEN 'quality_funding' THEN 'FUNDING_EVENT' END
        WHERE j.kind IN ('quality_entity','quality_funding') AND NOT j.paused
        AND j.status NOT IN ('completed','failed') AND (s.quality_status IS NULL OR s.quality_status<>'ACTIVE')
        ORDER BY j.created_at,j.id LIMIT %s""",(max(1,min(int(limit),1000)),))
    results=[(job['id'],quarantine_quality_job(job)) for job in jobs]
    return {'paused':sum(bool(result) for _,result in results),'job_ids':[jid for jid,result in results if result],
            'network_requests':0,'channels_changed':0,'new_quality_runs':0}


def _refresh_live_contexts(claims):
    """Use current admitted facts in memory; historical saved contexts stay intact."""
    ids={row.get('fact_id') or row.get('id') for claim in claims for key in ('contexts','raw_fact_refs')
         for row in (claim.get('context') or {}).get(key,[]) if row.get('fact_id') or row.get('id')}
    current=db.rows('''SELECT f.id AS fact_id,f.quote,f.field,f.value,f.article_id,f.article_version,
        f.document->>'source_url' AS source_url,a.url AS current_url,a.title,a.document->'links' AS links
        FROM cq_active_facts f JOIN articles a ON a.id=f.article_id AND a.version=f.article_version
        WHERE f.id=ANY(%s) AND f.active AND a.duplicate_of IS NULL
        AND NOT EXISTS(SELECT 1 FROM corpus_record_state q WHERE q.record_type='ARTICLE' AND q.record_id=a.id AND q.quality_status IN ('REMOVED','QUARANTINED'))''',(list(ids),)) if ids else []
    current={row['fact_id']:row for row in current}
    contexts={};result=[]
    for original in claims:
        claim=dict(original);claim['context']=dict(original.get('context') or {})
        name=claim['subject_name']
        if name not in contexts:contexts[name]=_contexts(name)
        original_ids=[row.get('fact_id') or row.get('id') for row in claim['context'].get('contexts',[])]
        merged=[current[rid] for rid in original_ids if rid in current]+contexts[name]
        claim['context']['contexts']=list({row['fact_id']:row for row in merged}.values())
        if claim['record_type']=='funding':
            old=claim['context'].get('raw_fact_refs') or []
            ids={row.get('id') or row.get('fact_id') for row in old}
            claim['context']['raw_fact_refs']=[{**current[rid],'id':rid} for rid in ids if rid in current]
            claim['context']['raw_fact_ids']=[row['id'] for row in claim['context']['raw_fact_refs']]
        result.append(claim)
    return result


def start_quality_run(window_start='2025-01-01T00:00:00+08:00',window_end=None):
    import wi_scope
    end=window_end or datetime.now(BJ).isoformat()
    rid=db.uid();scope=wi_scope.current_scope()
    companies=db.rows('SELECT * FROM companies ORDER BY created_at,id')
    events=db.rows('SELECT * FROM funding_events ORDER BY created_at,id')
    db.one('''INSERT INTO quality_runs(id,agent_version,scope_version,window_start,window_end,counts,parameters)
        VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING id''',(rid,VERSION,(scope or {}).get('version_id'),window_start,end,
        _json({'raw_companies':len(companies),'raw_funding_events':len(events)}),
        _json({'raw_company_ids':[c['id'] for c in companies],'raw_funding_event_ids':[e['id'] for e in events],
               'old_frozen_scope_unchanged':True,'raw_preservation':'append_only_trusted_projection'})))
    jobs=[]
    for company in companies:
        contexts=_contexts(company['name']);assessment=_assessment(company['name'],contexts)
        normalized=assessment.get('normalized_name') or assessment.get('standard_name') or company['name']
        db.one('''INSERT INTO entity_assessments(id,run_id,raw_company_id,raw_name,normalized_name,entity_type,
            status,assessment,confidence) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id''',
            (db.uid(),rid,company['id'],company['name'],normalized,assessment.get('entity_type','Other'),
             'LOCALLY_REVIEWED',_json(assessment),assessment.get('confidence',0)))
        claim_context={'contexts':contexts,'assessment':assessment,'raw_company':company}
        ids=[]
        for field in ('identity','canonical_name','website','ai_relevance','founders','core_product'):
            raw=company['name'] if field in ('identity','canonical_name') else company['data'].get(field)
            row=_claim(rid,'company',company['id'],field,raw,
                       normalized if field in ('identity','canonical_name') else raw,normalized,claim_context)
            ids.append(row['id'])
        job=db.enqueue('quality_entity',{'run_id':rid,'record_type':'company','raw_record_id':company['id'],
                       'claim_ids':ids,'channel_id':'verification_search'},'quality-entity:'+rid+':'+company['id'])
        jobs.append(job['id'])
    for event in events:
        contexts=_contexts(event['company_name'])
        matching=db.rows("SELECT f.id,f.quote,f.article_id,f.article_version,f.value,f.document FROM cq_active_facts f JOIN articles a ON a.id=f.article_id AND a.version=f.article_version WHERE f.field='funding_event' AND f.entity_name=%s AND f.active AND a.duplicate_of IS NULL ORDER BY f.extracted_at",(event['company_name'],))
        linked=[f for f in matching if f['document'].get('evidence_group')==event['evidence_group'] or net.digest(f['quote'])==event['evidence_group']]
        raw={**(event.get('data') or {}),'company_name':event['company_name']}
        for key in ('round','amount_original','currency'):
            if not raw.get(key):raw[key]=event.get(key)
        context={'raw_event':event,'event':raw,'contexts':contexts,'raw_fact_ids':[f['id'] for f in linked],
                 'raw_fact_refs':linked,'original_evidence_group':event['evidence_group']}
        try:
            from wi_entities import funding_claims
            context['local_funding_review']=funding_claims(raw,contexts=contexts)
        except ImportError:pass
        fields=('company_name','round','amount_original','currency','investors','event_date')
        ids=[]
        for field in fields:
            row=_claim(rid,'funding',event['id'],field,raw.get(field),raw.get(field),event['company_name'],context)
            ids.append(row['id'])
        db.one('''INSERT INTO verified_funding_events(id,run_id,raw_funding_event_id,raw_group_refs,status)
            VALUES(%s,%s,%s,%s,'UNVERIFIED') RETURNING id''',(db.uid(),rid,event['id'],_json([f['id'] for f in linked])))
        jobs.append(db.enqueue('quality_funding',{'run_id':rid,'record_type':'funding','raw_record_id':event['id'],
                    'claim_ids':ids,'channel_id':'verification_search'},'quality-funding:'+rid+':'+event['id'])['id'])
    db.log('已保存全量企业/融资逐条核验任务；原始数据及旧范围不改',details={'run_id':rid,'companies':len(companies),'funding_events':len(events),'jobs':len(jobs)})
    return {'run_id':rid,'companies':len(companies),'funding_events':len(events),'job_ids':jobs,'raw_records_changed':0}


def _claim(run_id,record_type,rawid,field,raw,proposed,subject,context):
    return db.one('''INSERT INTO verification_claims(id,run_id,record_type,raw_record_id,field,raw_value,
        proposed_value,subject_name,context) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(run_id,record_type,raw_record_id,field) DO UPDATE SET raw_record_id=EXCLUDED.raw_record_id RETURNING *''',
        (db.uid(),run_id,record_type,rawid,field,_json(raw),_json(proposed),subject,_json(context)))


def _names(claim):
    contexts=claim['context'].get('raw_fact_refs') if claim['record_type']=='funding' else claim['context'].get('contexts',[])
    contexts=contexts or []
    assessment=(claim['context'].get('assessment') if claim['record_type']=='company' else None) or _assessment(claim['subject_name'],contexts)
    invalid=assessment.get('status')=='INVALID_CANDIDATE'
    names=[] if invalid else [assessment.get('normalized_name') or claim['subject_name']]
    if not invalid:
        # Nearby companies/investors are context, not aliases for an otherwise
        # valid candidate. Never relink it to a different mentioned company.
        return list(dict.fromkeys(str(n) for n in names if n and len(_name(n))>=2))
    # A polluted product mention must not be relinked to the maker just because
    # the surrounding sentence also names its company. Its literal prefix is a
    # search proposal only, never a verified company/alias on local evidence.
    prefix=re.match(r'^([A-Za-z][A-Za-z0-9_.-]{1,40})是前',claim['subject_name'])
    product_context=prefix and any(prefix[1] in c.get('quote','') and re.search(r'首款模型|产品|模型',c.get('quote','')) for c in contexts)
    if invalid and product_context and claim['record_type']=='company':return [prefix[1]]
    proposals=assessment.get('context_entity_proposals',[])
    independently_named={p.get('name') for p in proposals if isinstance(p,dict)
                         and p.get('role') in ('corporate_entity','company_owner','reported_company')}
    for proposal in proposals:
        if isinstance(proposal,dict):candidate=proposal.get('name') or proposal.get('normalized_name')
        else:candidate=str(proposal)
        connector=re.match(r'^(?:So|But|And|Now|Then|Meanwhile)\s+(.+)$',candidate or '')
        if (connector and connector[1] in independently_named
            and any(re.search(r'(?<![A-Za-z0-9])'+re.escape(connector[1])+r'(?![A-Za-z0-9])',c.get('quote','')) for c in contexts)):
            candidate=connector[1]
        if candidate and any(candidate in c.get('quote','') for c in contexts):names.append(candidate)
    return list(dict.fromkeys(str(n) for n in names if n and len(_name(n))>=2))


def _query(claim):
    names=_names(claim);name=' '.join(names[:2]) or claim['subject_name']
    if claim['record_type']=='company':return '"'+name+'" official company AI'
    raw=claim['context'].get('event',{})
    return ' '.join(str(v) for v in (name,raw.get('round'),raw.get('event_date'),'funding financing 融资') if v)


def _tier(source,names):
    host=net.origin(source['url']);domain=_registered_domain(host);stem=domain.split('.')[0]
    primary=host in PRIMARY_PUBLISHERS or any(host==x or host.endswith('.'+x) for x in PRIMARY_PUBLISHERS)
    if host==domain and any(_name(n)==_name(stem) for n in names):primary=True
    if host.endswith(('.gov','.gov.cn')) or '.gov.uk' in host:primary=True
    # A transaction participant's own explicit representation statement is a
    # primary record. A law-firm domain by itself is never sufficient.
    text=source.get('document',{}).get('text','')
    issuer=re.escape(stem)
    if any(re.search(r'(?<!\w)'+issuer+r'\s+(?:represented|represents|advised|advises)\s+'
                     +re.escape(name)+r'[^。.;；]{0,160}(?:financing|funding|round|融资)',text,re.I) for name in names):primary=True
    if any(re.search(r'(?<!\w)'+issuer+r'\s+(?:represented|represents|advised|advises)\s+'
                     +r'[^\n]{0,280}?\bin\s+'+re.escape(name)+r'[’\x27]s\s+[^\n]{0,120}?(?:funding|financing|round)',text,re.I) for name in names):primary=True
    if not any(host==x or host.endswith('.'+x) for x in MEDIA) and any(_brand_source(source,n) for n in names):primary=True
    if primary:return 'PRIMARY'
    if any(host==x or host.endswith('.'+x) for x in MEDIA):return 'SECONDARY'
    return 'TRACEABLE_PUBLIC'


def _brand_source(source,name):
    doc=source.get('document',{});brand=_name(name)
    # A customer's logo on a third-party application/hosting subdomain does
    # not establish domain ownership or the customer's corporate homepage.
    host=net.origin(source['url'])
    if host!=_registered_domain(host) and not any(host==x or host.endswith('.'+x) for x in PRIMARY_PUBLISHERS):return False
    if _name(doc.get('site_name'))==brand:return True
    for anchor in doc.get('brand_anchors',[]):
        if (anchor.get('location')=='site_navigation_brand' and _name(anchor.get('name'))==brand
            and net.origin(anchor.get('href',''))==net.origin(source['url'])):
            return True
    return False


def _registered_domain(host):
    """Conservative boundary for common public suffixes; never first label."""
    parts=host.lower().strip('.').split('.')
    if len(parts)<2:return host
    compound={'com.cn','net.cn','org.cn','gov.cn','edu.cn','co.uk','org.uk','ac.uk','com.au','co.jp','co.kr','com.hk','com.tw','com.sg'}
    count=3 if '.'.join(parts[-2:]) in compound else 2
    return '.'.join(parts[-count:])


def _number(text):
    try:
        from wi_entities import normalize_money
        return normalize_money(str(text))
    except ImportError:return {'original':str(text),'amount_base':None,'currency':None,'issues':['normalizer unavailable']}


def _polluted_identity_person_anchor(claim,source,names):
    """Bind a polluted raw mention using its own explicitly named executive.

    A same-name business on another domain remains a candidate when the raw
    quote gives a CEO/co-founder who is credited only on the first domain.
    No anchors are inferred from unrelated companies or normal raw names.
    """
    if claim['context'].get('assessment',{}).get('status')!='INVALID_CANDIDATE':return True
    fullname=r"([A-Z][A-Za-zÀ-ÖØ-öø-ÿ'-]+(?:\s+[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'-]+){1,3})"
    ceo=r'(?:CEO|chief executive officer)';founder=r'co[- ]?founder'
    role=r'(?:'+ceo+r'\s*(?:and|&)\s*'+founder+r'|'+founder+r'\s*(?:and|&)\s*'+ceo+r'|'+ceo+r'|'+founder+r')'
    anchors=[]
    for context in claim['context'].get('contexts',[]):
        for name in names:
            match=re.search(fullname+r'\s*,?\s*(?:the\s+)?('+role+r')\s+of\s+'+re.escape(name)+r'(?![A-Za-z0-9])',context.get('quote',''))
            if match:anchors.append((match[1],match[2],name))
    if not anchors:return True
    for person,original_role,name in anchors:
        needs_ceo=bool(re.search(ceo,original_role,re.I));needs_founder=bool(re.search(founder,original_role,re.I))
        for paragraph in source.get('document',{}).get('paragraphs',[]):
            original_text=paragraph.get('text','')
            # Some saved web-tool bylines concatenate an image-host URL and
            # the author's name. Add only that domain/name separator locally;
            # retain the original source and evidence quote verbatim.
            text=re.sub(r'((?:[A-Za-z0-9-]+\.)+[a-z]{2,10})(?='+re.escape(person)+r')',r'\1 ',original_text)
            match=re.search(r'(?<![A-Za-z0-9])'+re.escape(person)+r'\s*(?:[,|•—–-]\s*)?(?:is\s+(?:the\s+)?)?('+role+r')',text,re.I)
            if not match:continue
            if needs_ceo and not re.search(ceo,match[1],re.I):continue
            if needs_founder and not re.search(founder,match[1],re.I):continue
            following=text[match.end():]
            if re.match(r'\s+(?:of|at)\b',following,re.I) and not re.match(r'\s+(?:of|at)\s+'+re.escape(name)+r'(?![A-Za-z0-9])',following,re.I):continue
            return True
    return False


def _same_money(a,b):
    x,y=_number(a),_number(b)
    return bool(x.get('amount_base') and x.get('amount_base')==y.get('amount_base')
                and not (x.get('currency') and y.get('currency') and x['currency']!=y['currency'])
                and x.get('qualifier')==y.get('qualifier'))


def _normalize_amount_audits(claim):
    """Reclassify equal quantities without inferring a missing currency."""
    changed=[]
    for row in db.rows('''SELECT * FROM quality_corrections WHERE run_id=%s AND record_type=%s
        AND raw_record_id=%s AND field='amount_original' AND status='APPLIED_TO_TRUSTED_LAYER' ''',
        (claim['run_id'],claim['record_type'],claim['raw_record_id'])):
        if not _same_money(row['old_value'],row['new_value']):continue
        status='NORMALIZATION_ONLY'
        if db.one('''SELECT id FROM quality_corrections WHERE run_id=%s AND record_type=%s
            AND raw_record_id=%s AND field='amount_original' AND status=%s''',
            (row['run_id'],row['record_type'],row['raw_record_id'],status)):status+='_'+row['id']
        db.one('UPDATE quality_corrections SET status=%s WHERE id=%s RETURNING id',(status,row['id']))
        db.log('金额审计仅表达规范化，不计实质纠错；数量/限定词相同且无明确币种矛盾，币种缺失不作补全',
            details={'correction_id':row['id'],'previous_status':row['status'],'new_status':status,
                'audit_rule':'amount-quantity-currency-compatible-1','old_normalized':_number(row['old_value']),
                'new_normalized':_number(row['new_value']),'claim_id':claim['id'],'agent_version':VERSION})
        changed.append(row['id'])
    return changed


def candidate_evidence(claim,source):
    """Deterministic field assertions; no mere co-occurring name+amount proof."""
    if source['access_status']!='READ':return []
    names=_names(claim);tier=_tier(source,names)
    if claim['context'].get('assessment',{}).get('status')=='INVALID_CANDIDATE' and len(names)>1:return []
    raw_sources=set()
    for c in claim['context'].get('contexts',[]):
        url=c.get('source_url') or c.get('current_url')
        if url:
            try:raw_sources.add(net.canonical_url(url))
            except ValueError:pass
    independent=source['canonical_url'] not in raw_sources
    if not independent:return []
    findings=[]
    for paragraph in source['document'].get('paragraphs',[]):
        text=paragraph.get('text','');matched=None
        for name in names:
            occurrence=re.search(r'(?<![A-Za-z0-9])'+re.escape(name)+r'(?![A-Za-z0-9])',text,re.I)
            if occurrence:matched=occurrence[0];break
        if not matched:continue
        if claim['record_type']=='company':
            # A first-party self description binds the name to a unique domain.
            # Media mentions alone remain corroboration, never canonical merges.
            business=bool(re.search(r'company|platform|software|develop|build|technology|model|\bAPI\b|团队|公司|研发|开发|平台|产品|模型',text,re.I))
            host=net.origin(source['url']);stem=_registered_domain(host).split('.')[0]
            same_brand=(host==_registered_domain(host) and _name(matched)==_name(stem)) or _brand_source(source,matched)
            if not business and claim['field'] in ('identity','canonical_name','website','core_product'):continue
            assessment=claim['context'].get('assessment',{})
            kind=assessment.get('entity_type','Company')
            if (re.match(r'^'+re.escape(matched)+r'是前',claim['subject_name'],re.I)
                and any(re.search(r'首款模型|产品|模型',c.get('quote','')) for c in claim['context'].get('contexts',[]))):kind='Product'
            for proposal in assessment.get('context_entity_proposals',[]):
                if isinstance(proposal,dict) and proposal.get('name')==matched:kind=proposal.get('entity_type',kind)
            # A product is identified by its maker's explicit product statement,
            # not by pretending that product and corporate domains are equal.
            product_statement=kind=='Product' and bool(re.search(re.escape(matched)+r'[^。.!?]{0,80}(?:product|model|API|产品|模型|平台)',text,re.I))
            anchored_identity=_polluted_identity_person_anchor(claim,source,names)
            relation='SUPPORTS' if tier=='PRIMARY' and (same_brand or product_statement) and anchored_identity else 'CORROBORATES'
            identity={'name':matched,'website':'https://'+urlsplit(source['url']).netloc,
                   'entity_type':kind}
            if kind=='Product':identity['website']=source['canonical_url']
            field=claim['field'];value=identity
            if field=='canonical_name':value=matched
            elif field=='website':value=identity['website']
            elif field=='ai_relevance':
                own_statements=[sentence for sentence in re.split(r'[。.!?]',text)
                    if (re.search(re.escape(matched),sentence,re.I) or re.match(r'\s*(?:we\b|our\b|我们|本公司)',sentence,re.I))
                    and not re.search(r'customers?|clients?|客户|合作伙伴',sentence,re.I)]
                if not any(re.search(r'(?:is|build|develop|provide|our|我们|研发|开发|提供)[^。.!?]{0,100}(?:artificial intelligence|AI\s+(?:model|platform|infrastructure)|machine learning|人工智能|大模型|AI平台|机器学习)',s,re.I) for s in own_statements):continue
                value={'ai_related':'YES','ai_native':'UNVERIFIED','scope':'explicit_first_party_business_statement'}
            elif field=='founders':
                if kind not in ('Company','Investor','ResearchLab'):continue
                found=re.search(r'(?:founded|co-founded)\s+by\s+([A-Z][A-Za-z.]+(?:\s+[A-Z][A-Za-z.]+){1,3})|(?:创始人|创办人)[：:\s]*([\u4e00-\u9fff]{2,5})(?=[，。\s])',text)
                if not found:continue
                value=[{'name':found[1] or found[2],'role':'founder','statement_scope':'explicit_source'}]
            elif field=='core_product':
                # Mission statements, resources and grant application programs
                # are not product evidence. Require an actual product relation.
                if re.search(r'\bgrants?\b|\bresources?\b|grant programs?|funding opportunities|申请资助|资助项目|公益资助|资源中心',text,re.I):continue
                product_relation=(re.search(re.escape(matched)+r'[^。.!?]{0,100}(?:is\s+(?:an?\s+)?(?:\w+\s+){0,3}(?:platform|software|API|model)|(?:provides?|builds?|develops?|offers?|launches?|introduced|released|announced)[^。.!?]{0,90}(?:product|platform|software|API|model)|(?:研发|开发|发布|推出|提供)[^。.!?]{0,60}(?:产品|平台|软件|模型))',text,re.I)
                    or product_statement)
                if not product_relation:continue
                value={'description':text,'scope':'publisher_statement_not_model_summary'}
            findings.append({'relation':relation,'value':value,'quote':text,'paragraph_id':paragraph['id'],
                             'source_tier':tier,'independent_external':True})
            continue
        if not FUNDING.search(text):continue
        # Valuation, totals, prospective targets and fund closes are separate
        # financial quantities and cannot confirm a completed company round.
        if re.search(r'拟融资|计划融资|寻求融资|募资目标|项目融资|项目贷款|project\s+financ(?:e|ing)|fund\s+(?:size|close)|raised\s+(?:a|its)\s+fund',text,re.I):continue
        raw=claim['context'].get('event',{});rounds=ROUND.findall(text)
        original_quotes='\n'.join(c.get('quote','') for c in claim['context'].get('raw_fact_refs',[]))
        if re.search(r'项目融资|项目贷款|project\s+financ(?:e|ing)|debt\s+facilit',original_quotes,re.I):continue
        original_rounds=list(dict.fromkeys(ROUND.findall(original_quotes)))
        expected_round=raw.get('round') or (original_rounds[0] if len({_round(r) for r in original_rounds})==1 else None)
        round_agrees=bool(expected_round and any(_round(r)==_round(expected_round) for r in rounds))
        years=re.findall(r'(?<!\d)(?:19|20)\d{2}(?!\d)',text);rawyear=re.search(r'(?:19|20)\d{2}',str(raw.get('event_date') or ''))
        if rawyear and years and rawyear[0] not in years and claim['field']!='event_date':continue
        anchored=round_agrees and (not rawyear or bool(rawyear[0] in years or rawyear[0] in str(source.get('published_at') or '')))
        field=claim['field'];value=None
        if field=='company_name':value=matched
        elif field=='round' and round_agrees:value=next(r for r in rounds if _round(r)==_round(expected_round))
        elif field=='event_date':
            date_match=re.search(r'\b(20\d{2})[-年/](\d{1,2})(?:[-月/](\d{1,2}))?',text)
            if date_match and round_agrees:value=date_match[0];anchored=True
        elif field in ('amount_original','currency'):
            for sentence in re.split(r'[。;；]|(?<=[.!?])\s+',text):
                if not FUNDING.search(sentence) or not re.search(re.escape(matched),sentence,re.I):continue
                # An amount is tied to an explicit financing verb, never just
                # anywhere in the paragraph containing the company's name.
                target=re.search(re.escape(matched)+r'[’\x27]s\s+(?=[^。;；]{0,100}(?:funding|financing|round))([^。;；]{0,100})',sentence,re.I)
                if not target:
                    target=re.search(r'(?:rais(?:ed|es|ing)|secur(?:ed|es)|announc(?:ed|es)\s+(?=[^。;；]{0,75}(?:funding|financing|round|Series))|(?:represented|represents|advised|advises)\s+'+re.escape(matched)+r'\s+in\s+(?=[^。;；]{0,100}(?:financing|funding|round))|融资(?:金额)?(?:达|为|约)?|筹集|完成(?:了)?|获得(?:了)?|获投)\s*([^。;；]{0,100})',sentence,re.I)
                if not target:continue
                tail=re.split(r'估值|valuation|累计|total funding|to date',target[1],maxsplit=1,flags=re.I)[0]
                if re.search(r'累计|总计|in total|to date|over its lifetime',target[1],re.I):continue
                for amount in MONEY.finditer(tail):
                    adjacent=target[1][max(0,amount.start()-20):amount.end()+20]
                    if re.search(r'(?:at|valued at|估值)\s*'+re.escape(amount[0])+r'|'+re.escape(amount[0])+r'\s*(?:valuation|估值)',adjacent,re.I):continue
                    number=_number(amount[0])
                    if not number.get('amount_base'):continue
                    if field=='amount_original':value=amount[0].strip()
                    else:value=number.get('currency')
                    if value is None:continue
                    break
                if value:break
        elif field=='investors':
            listed=raw.get('investors') or []
            if isinstance(listed,str):listed=[listed]
            supported=[]
            for investor in listed:
                name=(investor.get('reported_name') or investor.get('standard_name') or investor.get('name')) if isinstance(investor,dict) else str(investor)
                role=(investor.get('role') or '').lower() if isinstance(investor,dict) else ''
                occurrence=re.search(r'(?<![A-Za-z0-9])'+re.escape(name or '')+r'(?![A-Za-z0-9])',text,re.I)
                if not name or not occurrence:continue
                following=text[occurrence.end():].lstrip()
                if (re.search(r'[\u4e00-\u9fff]',name) and following and
                    not re.match(r'[，,。.;；、）)\s]|参与|领投|跟投|共同|联合|投资|和|及|等',following)):
                    # A partial grammatical token such as 红杉中国参 followed
                    # by 与领投 is not the institution's disclosed name.
                    continue
                escaped=re.escape(name)
                lead=bool(re.search(r'(?:led by|co-led by)(?:(?!participation|\bwith\b|alongside|跟投)[^。.;；]){0,70}'+escaped+r'|'+escaped+r'[^。.;；]{0,15}领投',text,re.I))
                follow=bool(re.search(r'(?:participation (?:from|by)|participants? include)[^。.;；]{0,70}'+escaped+r'|'+escaped+r'[^。.;；]{0,15}跟投',text,re.I))
                if re.search(r'lead|领投',role) and not lead:continue
                if re.search(r'participant|follow|跟投',role) and not follow:continue
                if not (lead or follow or re.search(escaped+r'[^。.;；]{0,15}投资',text)):continue
                supported.append(investor)
            if supported and len(supported)==len(listed):value=supported
        if value is not None:
            findings.append({'relation':'SUPPORTS' if tier=='PRIMARY' and anchored else 'CORROBORATES',
                'value':value,'quote':text,'paragraph_id':paragraph['id'],'source_tier':tier,
                'independent_external':True,'event_context_anchored':anchored})
    return findings


def add_evidence(claim,source,finding,query):
    if _quality_hold(claim['record_type'],claim['raw_record_id']) or _source_quality_blocked(source['id']):return None
    if not finding.get('quote') or finding['quote'] not in source['document'].get('text','\n\n'.join(p['text'] for p in source['document'].get('paragraphs',[]))):
        raise ValueError('证据引句必须存在于实际保存的来源正文')
    key=_key([source['canonical_url'],claim['field'],finding['quote'],finding['relation'],finding['value']])
    return db.one('''INSERT INTO verification_evidence(id,run_id,claim_id,source_id,field,relation,value,quote,
        paragraph_id,query,independence_group,independent_external,evidence_hash,validity_status,validated_by,validated_at)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'ACTIVE',%s,now())
        ON CONFLICT(claim_id,evidence_hash) DO UPDATE SET validity_status='ACTIVE',validated_by=EXCLUDED.validated_by,
            validated_at=now(),invalid_reason='' RETURNING *''',
        (db.uid(),claim['run_id'],claim['id'],source['id'],claim['field'],finding['relation'],_json(finding['value']),
         finding['quote'],finding['paragraph_id'],query,source['independence_group'],
         finding.get('independent_external',False),key,VERSION))


def revalidate_claim_evidence(claim):
    """Retain old assertions while withdrawing ones the current rules reject."""
    old=db.rows('SELECT * FROM verification_evidence WHERE claim_id=%s AND validated_by<>%s',(claim['id'],VERSION))
    sources={};retracted=[]
    for row in old:
        if _source_quality_blocked(row['source_id'],row['id']):continue
        source=sources.get(row['source_id'])
        if source is None:
            source=db.one('SELECT * FROM verification_sources WHERE id=%s',(row['source_id'],));sources[row['source_id']]=source
        findings=candidate_evidence(claim,source) if source else []
        keys={_key([source['canonical_url'],claim['field'],f['quote'],f['relation'],f['value']]) for f in findings}
        active=row['evidence_hash'] in keys
        db.one('''UPDATE verification_evidence SET validity_status=%s,validated_by=%s,validated_at=now(),invalid_reason=%s
            WHERE id=%s RETURNING id''',('ACTIVE' if active else 'RETRACTED',VERSION,
            '' if active else '当前规则重新比对原实访正文后，不再满足此字段/来源归属/产品或融资角色断言；原断言及旧决策保留',row['id']))
        if not active:retracted.append(row['id'])
    if retracted:db.log('核验旧证据断言已撤回；原始实访与旧决策保留',details={'claim_id':claim['id'],'evidence_ids':retracted,'agent_version':VERSION})
    return retracted


def _withdraw_current_projection(claim,status):
    """Revoke current trust, without deleting prior entities/audits/decisions."""
    identity=claim['record_type']=='company' and claim['field']=='identity'
    if identity:
        prior=db.one('SELECT verified_entity_id FROM entity_assessments WHERE run_id=%s AND raw_company_id=%s',(claim['run_id'],claim['raw_record_id']))
        entity_id=(prior or {}).get('verified_entity_id')
        if entity_id:
            db.one("UPDATE verified_entities SET trusted_fields='{}',review_status='UNVERIFIED',confidence=0 WHERE id=%s RETURNING id",(entity_id,))
            db.one("UPDATE verified_funding_events SET verified_entity_id=NULL,event_fingerprint=NULL,status='PARTIALLY_VERIFIED',updated_at=now() WHERE verified_entity_id=%s RETURNING id",(entity_id,))
            db.log('企业当前可信身份关联已撤回；旧实体元数据与字段决策保留',details={'run_id':claim['run_id'],'raw_company_id':claim['raw_record_id'],'old_verified_entity_id':entity_id,'new_status':status,'agent_version':VERSION})
        db.one('''UPDATE entity_assessments SET verified_entity_id=NULL,website=NULL,review_status='NEEDS_REVIEW',last_verified_at=NULL
            WHERE run_id=%s AND raw_company_id=%s RETURNING id''',(claim['run_id'],claim['raw_record_id']))
    rows=db.rows('''SELECT * FROM quality_corrections WHERE run_id=%s AND record_type=%s AND raw_record_id=%s
        AND (%s OR field=%s) AND status IN ('APPLIED_TO_TRUSTED_LAYER','ENRICHED_TRUSTED_FIELD')''',
        (claim['run_id'],claim['record_type'],claim['raw_record_id'],identity,claim['field']))
    for row in rows:
        name='RETRACTED_BY_POLICY'
        if db.one('''SELECT id FROM quality_corrections WHERE run_id=%s AND record_type=%s AND raw_record_id=%s AND field=%s AND status=%s''',
                  (row['run_id'],row['record_type'],row['raw_record_id'],row['field'],name)):name+='_'+row['id']
        db.one('UPDATE quality_corrections SET status=%s WHERE id=%s RETURNING id',(name,row['id']))
        db.log('可信字段修订已撤回；原 old/new/reason/evidence 完整保留',details={'correction_id':row['id'],'previous_status':row['status'],'new_status':name,'claim_id':claim['id'],'decision_status':status,'agent_version':VERSION})


def decide(claim_id):
    claim=db.one('SELECT * FROM verification_claims WHERE id=%s',(claim_id,))
    hold=_quality_hold(claim['record_type'],claim['raw_record_id'])
    if hold:return {'claim_id':claim_id,'field':claim['field'],'status':'QUARANTINED_QUALITY','quality_hold':hold,'network_requests':0,'reason':'质量隔离暂停，历史决定保持不变'}
    claim=_refresh_live_contexts([claim])[0]
    revalidate_claim_evidence(claim)
    evidence=db.rows("SELECT * FROM verification_evidence WHERE claim_id=%s AND validity_status='ACTIVE' AND validated_by=%s ORDER BY created_at",(claim_id,VERSION))
    evidence=[e for e in evidence if not _source_quality_blocked(e['source_id'],e['id'])]
    strong=[e for e in evidence if e['relation']=='SUPPORTS' and e['independent_external']]
    def equivalent(value):
        if claim['field']=='identity' and isinstance(value,dict):return [_name(value.get('name')),net.origin(value.get('website','')),value.get('entity_type')]
        if claim['field']=='canonical_name':return _name(value)
        if claim['field']=='website':return net.origin(value) if isinstance(value,str) else value
        if claim['field']=='round':return _round(value)
        if claim['field']=='amount_original':
            number=_number(value)
            if number.get('amount_base'):
                return [number['amount_base'],number.get('currency'),number.get('qualifier')]
        return value
    values={_key(equivalent(e['value'])):e['value'] for e in strong}
    if len(values)>1 and claim['field'] in ('core_product','founders','investors'):
        status='CORROBORATED';value=None;reason='多个支持性描述或多值名单尚待归并复核；不能把互补描述或不同语言当作反证'
    elif len(values)>1:status='CONFLICT';value=None;reason='来源存在不同字段值，未任意择一；需核对是否同轮/不同披露口径'
    elif values:status='VERIFIED';value=next(iter(values.values()));reason='有独立实际访问来源的明确字段证据；融资字段还要求轮次/年份锚定'
    elif evidence:status='CORROBORATED';value=None;reason='发现相关证据，但来源或事件关联条件不足，未进入可信字段'
    else:
        status='INSUFFICIENT_EVIDENCE';value=None
        attempted=db.one('SELECT id FROM verification_searches WHERE claim_id=%s LIMIT 1',(claim_id,))
        reason=('真实检索未取得满足条件的独立字段证据；不代表主张错误或企业不存在' if attempted else
                '尚未取得该主张的实际检索和实访证据；保留待查，不把未知判为错误')
    with db.connection() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('claim-decision:'+claim_id,))
        version=conn.execute('SELECT COALESCE(max(version),0)+1 AS n FROM verification_decisions WHERE claim_id=%s',(claim_id,)).fetchone()['n']
        conn.execute('''INSERT INTO verification_decisions(id,claim_id,version,status,value,reason,evidence_ids,agent_version)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s)''',(db.uid(),claim_id,version,status,_json(value),reason,_json([e['id'] for e in evidence]),VERSION))
        conn.execute('''UPDATE verification_claims SET status=%s,reason=%s,proposed_value=COALESCE(%s,proposed_value),
            evidence_count=%s,decision_version=%s,verified_at=CASE WHEN %s='VERIFIED' THEN now() ELSE NULL END,
            updated_at=now() WHERE id=%s''',(status,reason,_json(value) if value is not None else None,len(evidence),version,status,claim_id))
    if status!='VERIFIED':_withdraw_current_projection(claim,status)
    if status in ('CONFLICT','INSUFFICIENT_EVIDENCE','CORROBORATED'):
        _review(claim,reason,[e['value'] for e in strong])
    if status=='CONFLICT':
        if claim['record_type']=='funding':
            db.one('''UPDATE verified_funding_events SET fields=fields-%s,status='CONFLICT',updated_at=now()
                WHERE run_id=%s AND raw_funding_event_id=%s RETURNING id''',(claim['field'],claim['run_id'],claim['raw_record_id']))
        else:
            db.one('''UPDATE verified_entities SET review_status='CONFLICT' WHERE id IN
                (SELECT verified_entity_id FROM entity_assessments WHERE run_id=%s AND raw_company_id=%s)
                RETURNING id''',(claim['run_id'],claim['raw_record_id']))
    if status=='VERIFIED':
        db.one("UPDATE human_review_tasks SET status='AUTO_RESOLVED',updated_at=now() WHERE claim_id=%s AND status='OPEN' RETURNING id",(claim_id,))
        _project(claim,value,evidence)
        # Alphabetical job order can confirm a product/founder field before
        # identity. Once identity is known, project those earlier decisions as
        # their actual values and append their audits too.
        if claim['record_type']=='company' and claim['field']=='identity':
            for other in db.rows("SELECT * FROM verification_claims WHERE run_id=%s AND raw_record_id=%s AND record_type='company' AND field<>'identity' AND status='VERIFIED'",(claim['run_id'],claim['raw_record_id'])):
                previous=db.rows("SELECT * FROM verification_evidence WHERE claim_id=%s AND relation='SUPPORTS' AND validity_status='ACTIVE' AND validated_by=%s",(other['id'],VERSION))
                _project(other,other['proposed_value'],previous)
    elif claim['record_type']=='company' and claim['field']=='identity':
        db.one('''UPDATE entity_assessments SET status=%s,identity_status=%s,evidence_count=%s,
            updated_at=now() WHERE run_id=%s AND raw_company_id=%s RETURNING id''',
            (status,status,len(evidence),claim['run_id'],claim['raw_record_id']))
    elif claim['record_type']=='company' and status!='VERIFIED':
        db.one('''UPDATE verified_entities SET trusted_fields=trusted_fields-%s WHERE id IN
            (SELECT verified_entity_id FROM entity_assessments WHERE run_id=%s AND raw_company_id=%s)
            RETURNING id''',(claim['field'],claim['run_id'],claim['raw_record_id']))
    if claim['record_type']=='funding':
        records=db.rows("SELECT field,status,proposed_value FROM verification_claims WHERE run_id=%s AND record_type='funding' AND raw_record_id=%s",(claim['run_id'],claim['raw_record_id']))
        field_states={r['field']:r['status'] for r in records}
        complete={r['field']:r['proposed_value'] for r in records if r['status']=='VERIFIED'}
        projection=db.one('SELECT verified_entity_id FROM verified_funding_events WHERE run_id=%s AND raw_funding_event_id=%s',(claim['run_id'],claim['raw_record_id']))
        overall=('CONFLICT' if 'CONFLICT' in field_states.values() else 'VERIFIED' if projection and projection['verified_entity_id'] and records and len(complete)==len(records)
                 else 'PARTIALLY_VERIFIED' if complete else 'INSUFFICIENT_EVIDENCE')
        db.one('''UPDATE verified_funding_events SET fields=%s,field_statuses=%s,status=%s,updated_at=now()
            WHERE run_id=%s AND raw_funding_event_id=%s RETURNING id''',
            (_json(complete),_json(field_states),overall,claim['run_id'],claim['raw_record_id']))
    return {'claim_id':claim_id,'field':claim['field'],'status':status,'value':value,'reason':reason,'evidence_count':len(evidence)}


def _review(claim,reason,values=None):
    db.one('''INSERT INTO human_review_tasks(id,run_id,record_type,raw_record_id,claim_id,reason,conflict_values)
        VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(run_id,record_type,raw_record_id,reason)
        DO UPDATE SET status='OPEN',updated_at=now() RETURNING id''',(db.uid(),claim['run_id'],claim['record_type'],claim['raw_record_id'],claim['id'],reason,_json(values or [])))


def _project(claim,value,evidence):
    if _quality_hold(claim['record_type'],claim['raw_record_id']):return
    evidence=[e for e in evidence if not _source_quality_blocked(e['source_id'],e['id'])]
    if not any(e['relation']=='SUPPORTS' for e in evidence):return
    ids=[e['id'] for e in evidence if e['relation']=='SUPPORTS'];rid=claim['run_id']
    if claim['record_type']=='company':
        claims=db.rows("SELECT * FROM verification_claims WHERE run_id=%s AND record_type='company' AND raw_record_id=%s",(rid,claim['raw_record_id']))
        identity=next((c['proposed_value'] for c in claims if c['field']=='identity' and c['status']=='VERIFIED'),None)
        if not isinstance(identity,dict):return
        website=identity['website'];name=identity['name'];kind=identity.get('entity_type',claim['context'].get('assessment',{}).get('entity_type','Company'))
        if kind not in ('Company','Investor','Person','Product','ResearchLab','Media','University','Other'):kind='Other'
        trusted={c['field']:c['proposed_value'] for c in claims if c['status']=='VERIFIED'}
        trusted.update(name=name,website=website)
        entity=db.one('''INSERT INTO verified_entities(id,canonical_key,canonical_name,entity_type,website,trusted_fields,evidence_ids,confidence)
            VALUES(%s,%s,%s,%s,%s,%s,%s,0.9) ON CONFLICT(canonical_key) DO UPDATE SET
            trusted_fields=EXCLUDED.trusted_fields,evidence_ids=EXCLUDED.evidence_ids,review_status='AGENT_VERIFIED',confidence=0.9,
            last_verified_at=now() RETURNING *''',(db.uid(),_key(net.origin(website)+'|'+_name(name)),name,kind,website,
            _json(trusted),_json(ids)))
        db.one('''UPDATE entity_assessments SET status='VERIFIED',identity_status='VERIFIED',normalized_name=%s,entity_type=%s,website=%s,
            verified_entity_id=%s,evidence_count=%s,review_status='AGENT_VERIFIED',last_verified_at=now(),updated_at=now()
                WHERE run_id=%s AND raw_company_id=%s RETURNING id''',(name,kind,website,entity['id'],len(ids),rid,claim['raw_record_id']))
        new_value=name if claim['field'] in ('identity','canonical_name') else value
        if claim['field'] not in ('identity','canonical_name'):
            prior=db.one('''SELECT * FROM quality_corrections WHERE run_id=%s AND record_type='company'
                AND raw_record_id=%s AND field=%s AND status IN ('APPLIED_TO_TRUSTED_LAYER','ENRICHED_TRUSTED_FIELD')
                ORDER BY corrected_at LIMIT 1''',(rid,claim['raw_record_id'],claim['field']))
            if prior and prior['new_value']==name and new_value!=name:
                superseded='SUPERSEDED'
                collision=db.one('''SELECT id FROM quality_corrections WHERE run_id=%s AND record_type='company'
                    AND raw_record_id=%s AND field=%s AND status='SUPERSEDED' ''',(rid,claim['raw_record_id'],claim['field']))
                if collision:superseded='SUPERSEDED_'+prior['id']
                db.one('UPDATE quality_corrections SET status=%s WHERE id=%s RETURNING id',(superseded,prior['id']))
                db.one('''INSERT INTO quality_corrections(id,run_id,record_type,raw_record_id,field,old_value,new_value,
                    reason,evidence_ids,agent_version,status) VALUES(%s,%s,'company',%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT(run_id,record_type,raw_record_id,field,status) DO NOTHING RETURNING id''',
                    (db.uid(),rid,claim['raw_record_id'],claim['field'],_json(prior['old_value']),_json(new_value),
                     '修正旧审计字段误写公司名的问题；原审计已SUPERSEDED且值完整保留，原ID='+prior['id'],_json(ids),VERSION,prior['status']))
    else:
        claims=db.rows("SELECT * FROM verification_claims WHERE run_id=%s AND record_type='funding' AND raw_record_id=%s",(rid,claim['raw_record_id']))
        fields={c['field']:c['proposed_value'] for c in claims if c['status']=='VERIFIED'}
        statuses={c['field']:c['status'] for c in claims};required={'company_name','round','amount_original','currency','investors','event_date'}
        entity=None
        if fields.get('company_name'):
            candidates=db.rows('SELECT * FROM verified_entities WHERE canonical_name=%s AND review_status=%s',
                              (fields['company_name'],'AGENT_VERIFIED'))
            company_claim=next((c for c in claims if c['field']=='company_name'),None)
            source_urls=db.rows('''SELECT s.url FROM verification_sources s JOIN verification_evidence e ON e.source_id=s.id
                WHERE e.claim_id=%s AND e.relation='SUPPORTS' AND e.validity_status='ACTIVE' AND e.validated_by=%s ''',((company_claim or claim)['id'],VERSION))
            entity=next((candidate for candidate in candidates if any(net.origin(candidate['website'])==net.origin(s['url']) for s in source_urls)),None)
        status='VERIFIED' if entity and all(statuses.get(k)=='VERIFIED' for k in required) else 'PARTIALLY_VERIFIED'
        fingerprint=_key([entity['id'],_round(fields['round']),fields['event_date']]) if status=='VERIFIED' else None
        db.one('''UPDATE verified_funding_events SET fields=%s,field_statuses=%s,status=%s,evidence_ids=%s,
            verified_entity_id=%s,event_fingerprint=%s,
            updated_at=now() WHERE run_id=%s AND raw_funding_event_id=%s RETURNING id''',
            (_json(fields),_json(statuses),status,_json(ids),entity['id'] if entity else None,fingerprint,rid,claim['raw_record_id']))
        new_value=value
    comparable=claim['raw_value']
    if claim['field']=='identity' and isinstance(value,dict):new_value=value['name']
    semantically_same=(_name(comparable)==_name(new_value) if claim['field'] in ('identity','canonical_name','company_name') else
                       _round(comparable)==_round(new_value) if claim['field']=='round' else
                       _same_money(comparable,new_value)
                       if claim['field']=='amount_original' else comparable==new_value)
    if semantically_same and claim['field']=='amount_original':_normalize_amount_audits(claim)
    if not semantically_same:
        completion=comparable is None
        correction_status='ENRICHED_TRUSTED_FIELD' if completion else 'APPLIED_TO_TRUSTED_LAYER'
        db.one('''INSERT INTO quality_corrections(id,run_id,record_type,raw_record_id,field,old_value,new_value,
            reason,evidence_ids,agent_version,status) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT(run_id,record_type,raw_record_id,field,status) DO NOTHING RETURNING id''',
            (db.uid(),rid,claim['record_type'],claim['raw_record_id'],claim['field'],_json(comparable),_json(new_value),
             ('外部证据补充原空字段；不计为原字段错误' if completion else '依据字段级外部证据纠正实质不同的可信字段；原始企业/融资/事实不覆盖'),
             _json(ids),VERSION,correction_status))


def run_verification_job(job):
    hold=quarantine_quality_job(job)
    if hold:return hold
    p=job['payload'];claims=db.rows('SELECT * FROM verification_claims WHERE id=ANY(%s) ORDER BY field',(p['claim_ids'],))
    if not claims:raise ValueError('缺少持久化待核验主张')
    claims=_refresh_live_contexts(claims)
    revalidation=bool(p.get('revalidation_only'))
    query='已保存实访来源按当前规则重新核验；不发起联网请求' if revalidation else _query(claims[0])
    search=None if revalidation else net.search(p['run_id'],claims[0]['id'],query,job['id'],subjects=_names(claims[0]))
    sources=[]
    if search:
        for item in search['results'][:3]:
            hold=quarantine_quality_job(job)
            if hold:return hold
            try:sources.append(net.read_source(p['run_id'],item['url']))
            except Exception as exc:
                if getattr(exc,'channel_state','')=='QUOTA_EXHAUSTED':raise
                # Source-local authorization/robots restrictions do not stop a
                # different accessible result. The source failure is evidence.
                db.log('核验来源受限；保留主张并继续其他合法来源','warning',job['id'],
                       {'host':net.origin(item['url']),'error_type':type(exc).__name__})
    # Imported real web-tool evidence is also processed, but never snippets
    # alone or records of a merely configured service.
    sources+=db.rows("SELECT * FROM verification_sources WHERE run_id=%s AND access_status='READ'",(p['run_id'],))
    seen=set();decisions=[]
    for claim in claims:
        hold=quarantine_quality_job(job,[decision['claim_id'] for decision in decisions])
        if hold:return hold
        for source in sources:
            if _source_quality_blocked(source['id']):continue
            if (claim['id'],source['id']) in seen:continue
            seen.add((claim['id'],source['id']))
            for finding in candidate_evidence(claim,source):add_evidence(claim,source,finding,query)
        decision=decide(claim['id'])
        if decision['status']=='QUARANTINED_QUALITY':
            hold=quarantine_quality_job(job,[item['claim_id'] for item in decisions])
            if hold:return hold
        decisions.append(decision)
    if p['record_type']=='company':
        final=next((decision for decision in decisions if decision['field']=='identity'),None)
        if final:
            check=({'last_revalidation_at':datetime.now(timezone.utc).isoformat(),
                    'last_revalidation_version':VERSION} if revalidation else
                   {'last_check':{'attempted_at':datetime.now(timezone.utc).isoformat(),'query':query,
                    'search_id':search['id'] if search else None,'actual_search_succeeded':bool(search)}})
            db.one('''UPDATE entity_assessments SET status=%s,identity_status=%s,
                assessment=assessment || %s,updated_at=now() WHERE run_id=%s AND raw_company_id=%s RETURNING id''',
                (final['status'],final['status'],_json(check),p['run_id'],p['raw_record_id']))
    refresh_run(p['run_id'])
    return {'delivery_status':'PARTIAL' if any(d['status']!='VERIFIED' for d in decisions) else 'COMPLETED',
            'run_id':p['run_id'],'record_type':p['record_type'],'raw_record_id':p['raw_record_id'],
            'search_id':search['id'] if search else None,'query':query,'decisions':decisions,
            'raw_records_changed':0,'verification_agent_version':VERSION,'revalidation_only':revalidation}


def refresh_run(run_id):
    states=db.rows('SELECT status,count(*) AS n FROM verification_claims WHERE run_id=%s GROUP BY status',(run_id,))
    job_states=db.rows("SELECT status,count(*) AS n FROM jobs WHERE payload->>'run_id'=%s AND kind IN ('quality_entity','quality_funding') GROUP BY status",(run_id,))
    active=sum(r['n'] for r in job_states if r['status'] in ('queued','running','retry_wait'))
    blocked=sum(r['n'] for r in job_states if r['status'] in ('quota_exhausted','rate_limited','auth_required','blocked'))
    pending=active+blocked;status='RUNNING' if active else 'BLOCKED' if blocked else 'REVIEW_REQUIRED'
    db.one("UPDATE quality_runs SET counts=counts || %s,status=%s,finished_at=CASE WHEN %s=0 THEN now() ELSE NULL END WHERE id=%s RETURNING id",
           (_json({'claims_by_status':states,'pending_jobs':pending,'active_jobs':active,'blocked_jobs':blocked,'job_states':job_states}),status,pending,run_id))
    return {'pending_jobs':pending,'active_jobs':active,'blocked_jobs':blocked,'status':status,'claims_by_status':states}


def import_tool_evidence(run_id,manifest_path):
    """CLI-only bridge for root-recorded actual web-tool calls, not an HTTP flag."""
    path=Path(manifest_path).resolve()
    if not any(path.is_relative_to(root.resolve()) for root in (db.ROOT/'acceptance',db.ROOT/'runtime'/'verification'/'tool-evidence')):
        raise ValueError('工具证据必须位于本机受控验收/工具证据目录')
    manifest=json.loads(path.read_text('utf-8-sig'));imported=[]
    for record in manifest.get('sources',[]):
        if record.get('provider') not in ('web_tool','web.run','web__run') or not record.get('tool_ref_id') or not record.get('query'):
            raise ValueError('缺少实际检索查询、工具名或实访引用，不接受actual_access=true作为证明')
        url=record.get('actual_url') or record.get('url');text=record.get('text','')
        if not url or not text or record.get('source_text_sha256')!=net.digest(text):raise ValueError('来源URL或工具正文哈希不匹配')
        if not record.get('accessed_at'):raise ValueError('缺少实际访问时间')
        doc={'url':url,'title':record.get('title',''),'publisher':record.get('publisher',''),
             'site_name':record.get('site_name'),'brand_anchors':record.get('brand_anchors',[]),
             'published_at':record.get('published_at'),'text':text,
             'paragraphs':[{'id':'p'+str(i+1),'text':x} for i,x in enumerate(re.split(r'\n\s*\n',text)) if x.strip()],
             'access_proof':{'method':'web_tool','tool_ref_id':record['tool_ref_id'],
                             'accessed_at':record['accessed_at'],'manifest_sha256':net.digest(path.read_text('utf-8-sig'))}}
        source=net.store_source(run_id,url,doc,record.get('http_status'),record.get('response_type'),
                               proof=doc['access_proof'],publisher=record.get('publisher',''))
        net.save_search(run_id,None,record['query'],record['provider'],[{'url':url,'title':doc['title']}])
        imported.append(source['id'])
    # Reconciliation is independent of importing; root may ingest several
    # sources before finalizing a claim and thereby expose conflicts.
    return {'imported_source_ids':imported,'conclusions_imported':False}


def reconcile_run(run_id):
    sources=db.rows("SELECT * FROM verification_sources WHERE run_id=%s AND access_status='READ'",(run_id,))
    count=0
    for claim in db.rows('SELECT * FROM verification_claims WHERE run_id=%s',(run_id,)):
        for source in sources:
            for finding in candidate_evidence(claim,source):
                add_evidence(claim,source,finding,'实际保存外部来源重审；原查询见verification_searches')
        decide(claim['id']);count+=1
    refresh_run(run_id)
    return {'claims_reconciled':count,'raw_records_changed':0}


def repair_projection_audit(run_id,record_type=None):
    """Append correct audit values; prior wrong rows retain all values/history."""
    before=db.one("SELECT count(*) AS n FROM quality_corrections WHERE run_id=%s AND status LIKE 'SUPERSEDED%%'",(run_id,))['n']
    for claim in db.rows("SELECT * FROM verification_claims WHERE run_id=%s AND record_type='company' AND status='VERIFIED' AND %s",(run_id,record_type in (None,'company'))):
        evidence=db.rows("SELECT * FROM verification_evidence WHERE claim_id=%s AND relation='SUPPORTS' AND validity_status='ACTIVE' AND validated_by=%s",(claim['id'],VERSION))
        _project(claim,claim['proposed_value'],evidence)
    after=db.one("SELECT count(*) AS n FROM quality_corrections WHERE run_id=%s AND status LIKE 'SUPERSEDED%%'",(run_id,))['n']
    normalized=[];funding_claims=[]
    if record_type in (None,'funding'):
        funding_claims=db.rows("SELECT * FROM verification_claims WHERE run_id=%s AND record_type='funding' AND field='amount_original' AND status='VERIFIED'",(run_id,))
        for claim in funding_claims:normalized.extend(_normalize_amount_audits(claim))
    return {'superseded_incorrect_audit_rows':after-before,'normalization_only_audit_ids':normalized,
            'funding_amount_claims_checked':len(funding_claims),'old_values_preserved':True,'raw_records_changed':0}
