"""Shared proof thresholds. Counts are evidence admission, not factual inference."""
from urllib.parse import urlsplit
import re

PRIMARY_SOURCE_TYPES=frozenset({'official_financial','official_product','original_paper','official_benchmark','government','original_research_report','original_interview','official_investor'})
PUBLIC_VALUE_KEYS=frozenset({'value','amount','unit','currency','comparison','operator','scope','period','year','metric','round','start','end','lower','upper','is_estimate','method','minimum','maximum','benchmark','policy','protocol','model','date','trial','primary_endpoint','result','announcement_date','rounds','disclosure_status','basis','research_object','event_date','funding_date','financing_date','financing_month','funding_month','release_date','founding_date','founding_month'})


def source_host(edge):
    try:
        parsed=urlsplit(str(edge.get('source_url') or edge.get('url') or ''))
        if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password:return ''
        return parsed.hostname.casefold().removeprefix('www.')
    except (TypeError,ValueError):return ''


def primary_support(edge):
    return (edge.get('access_status')=='READ' and edge.get('relation')=='SUPPORTS'
            and edge.get('source_type') in PRIMARY_SOURCE_TYPES and bool(source_host(edge)))


def independence_group(edge):
    group=str(edge.get('independence_group') or '').strip()
    return group if group and not group.casefold().startswith(('same_','same-','repost','reprint')) else ''


def independently_corroborated(edges,reason):
    if not isinstance(reason,str) or not reason.strip():return False
    admitted=[e for e in edges if primary_support(e) and independence_group(e)]
    return (len(admitted)>=2 and len({independence_group(e) for e in admitted})>=2
            and len({source_host(e) for e in admitted})>=2)


def require_independent(edges,reason):
    if not independently_corroborated(edges,reason):
        raise ValueError('Independent verification requires two distinct READ primary SUPPORTS sources, provenance groups and hosts, with explicit independence reason; reposts do not count')


def source_edge(source,edge):
    return {**edge,'source_url':source.get('url'),'source_type':source.get('source_type'),'access_status':source.get('access_status')}


def display_evidence(rows,limit=3,conflict_first=False):
    """Keep relevant original support/conflicts and distinct groups before context."""
    pending=list(rows);selected=[];groups=set();hosts=set()
    first='CONFLICTS' if conflict_first else 'SUPPORTS'
    ranks={first:0,('SUPPORTS' if conflict_first else 'CONFLICTS'):1,'CONTEXT':2}
    while pending and len(selected)<limit:
        def key(row):
            group=independence_group(row);host=source_host(row)
            return (ranks.get(row.get('relation'),3),row.get('source_type') not in PRIMARY_SOURCE_TYPES,
                    not (group and group not in groups and host and host not in hosts),
                    not group or group in groups,not host or host in hosts,str(row.get('id') or ''))
        chosen=min(pending,key=key);pending.remove(chosen);selected.append(chosen)
        if independence_group(chosen):groups.add(independence_group(chosen))
        if source_host(chosen):hosts.add(source_host(chosen))
    return selected


_NOT_DISCLOSED=re.compile(r'未(?:予|曾|公开|对外)?披露|不(?:予|对外)?披露|未(?:予|公开|对外)?公布|未透露|不透露|undisclosed|not\s+(?:publicly\s+)?disclos|did\s+not\s+disclos|has\s+not\s+(?:been\s+)?disclos|terms\s+(?:were\s+)?not\s+(?:made\s+)?public',re.I)

def require_explicit_nondisclosure(value,edges,relation='SUPPORTS'):
    if not isinstance(value,dict) or value.get('disclosure_status')!='NOT_DISCLOSED':return
    if not any(e.get('relation')==relation and primary_support({**e,'relation':'SUPPORTS'}) and _NOT_DISCLOSED.search(str(e.get('quote') or '')) for e in edges):
        raise ValueError('NOT_DISCLOSED requires an explicit non-disclosure statement in READ primary SUPPORTS evidence; missing search results are not disclosure evidence')
