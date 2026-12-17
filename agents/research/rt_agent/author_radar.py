"""Versioned six-dimension API projection; never turn unknown evidence into zero."""
from urllib.parse import urlsplit
DIMENSIONS=(('research_output','科研产出'),('research_impact','研究影响力'),('originality','技术原创性'),('engineering','工程转化'),('education','院校学历'),('commercialization','商业化进展'))
def public_url(url):
    try:
        p=urlsplit(url or '')
        return url if p.scheme in ('https','http') and p.hostname and not p.username else None
    except ValueError:return None
def radar_data(metrics=None,sources=None,fields=None,evidence=None,updated_at=None,completeness=None):
    existing={m['metric_name']:m for m in metrics or []};sources=sources or {};fields=fields or []
    legacy={str(e['evidence_id']):e for e in evidence or []};result=[]
    for key,label in DIMENSIONS:
        m=existing.get(key,{})
        ids=list(m.get('evidence_ids') or [])
        related=[f for f in fields if f['key'].startswith('education.')] if key=='education' else []
        if key=='education':ids+= [i for f in related for i in f.get('evidence_ids',[])]
        items=[]
        for eid in dict.fromkeys(map(str,ids)):
            s=sources.get(eid) or legacy.get(eid)
            if not s:continue
            url=public_url(s.get('url') or s.get('source_url'))
            if not url:continue
            items.append(dict(evidence_id=eid,title=s.get('title') or s.get('source_claim_type') or eid,type=s.get('type') or 'original_source',url=url,note=s.get('quote') or '',updated_at=s.get('checked_at')))
        score=m.get('score',m.get('normalized_score'))
        if not isinstance(score,(float,int)) or isinstance(score,bool) or not 0<=score<=100 or not items:score=None
        missing=score is None or bool(m.get('missing_data_flag')) or m.get('missing_data_status','complete')!='complete'
        explanation=m.get('explanation') or m.get('scoring_method') or ('已核查学历事实；未采用院校声望排名替代个人能力评分，缺少经确认的评分规则时不赋分。' if key=='education' else '当前证据不足，待逐作者核验后评价。')
        result.append(dict(dimension_key=key,dimension_name=label,score=score,confidence=m.get('confidence') if m else None,
          verification_status='待核实' if score is None else '有证据评分（仍有缺口）' if missing else '已核实',
          evidence_count=len(items),explanation=explanation,evidence_items=items,updated_at=m.get('evaluated_at') or m.get('updated_at') or updated_at,
          missing_data_flag=missing,missing_data_status=m.get('missing_data_status') or ('scoring_rule_or_evidence_missing' if score is None else 'complete'),
          scoring_version=m.get('scoring_version') or 'six-dimensions-education-v2',details=related))
    return dict(schema_version='six-dimensions-education-v2',dimensions=result,evidence_completeness=completeness or {},updated_at=updated_at,scored_count=sum(x['score'] is not None for x in result))
def companies(facts=None,fields=None):
    values=[]
    for f in facts or []:
        if f['kind']=='company':values.append((f['value'],f.get('verification_status','needs_review'),[str(f['evidence_id'])]))
    for f in fields or []:
        v=f.get('value')
        if f['key'].startswith('company.') and isinstance(v,dict) and v.get('name') and (v.get('company_id') or v.get('relationship_type')):
            values.append((v,f['status'],f.get('evidence_ids',[])))
    merged={}
    for v,status,ids in values:
        url=public_url(v.get('official_website') or v.get('website'))
        key=v.get('company_id') or url or v.get('name')
        if not key:continue
        row=dict(company_id=v.get('company_id'),name=v.get('name') or '企业名称待核实',official_website=url,verification_status=status,
          relationship_type=v.get('relationship_type'),role=v.get('role') or v.get('company_role'),evidence_ids=ids,
          relationship_start=v.get('relationship_start'),relationship_end=v.get('relationship_end'),is_current=v.get('is_current'),source_as_of=v.get('source_as_of'),note=v.get('note'),related_products=v.get('related_products') or [],source_url=public_url(v.get('source_url')))
        merged[key]=row
    return list(merged.values())
