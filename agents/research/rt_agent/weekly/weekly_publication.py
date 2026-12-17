"""Normalize only existing official proceedings fields, never arXiv dates."""
from datetime import date
from urllib.parse import urlsplit

def official_publication(row):
    m=row.get('metadata') or {}
    if m.get('publication_status')!='published_proceedings_official_record':return None,'OFFICIAL_STATUS_MISSING'
    if m.get('metadata_source') not in {'pmlr','acl_anthology'}:return None,'UNSUPPORTED_DATE_SOURCE'
    if m.get('publication_date_precision')!='day':return None,'EXACT_DAY_MISSING'
    basis=m.get('publication_date_basis')
    if basis not in {'publisher_bibliographic_date_not_arxiv_submission','official_volume_online_publication_date'}:return None,'DATE_BASIS_UNVERIFIED'
    raw=m.get('publication_date')
    try:published=date.fromisoformat(raw)
    except (TypeError,ValueError):return None,'INVALID_DATE'
    if published>date.today():return None,'FUTURE_DATE'
    ev=m.get('publication_date_evidence') or {}
    url=ev.get('url') or ev.get('source_url') or m.get('source_url')
    host=urlsplit(url or '').hostname or ''
    if not any(host==h or host.endswith('.'+h) for h in ['proceedings.mlr.press','aclanthology.org']):return None,'PUBLISHER_URL_MISSING'
    if not m.get('raw_sha256'):return None,'SOURCE_SNAPSHOT_HASH_MISSING'
    return {'paper_id':row['id'],'formal_publication_date':published.isoformat(),'publication_status':'published_conference','formal_date_evidence':{'url':url,'status':'source_supported','basis':basis,'sha256':m['raw_sha256']},'source_version_id':row.get('current_metadata_version'),'author_names':m.get('authors') or []},None
