"""Keep source date claims separate from evidenced original version history."""
from datetime import date
import calendar
from .snapshot_proof import validated_snapshot_receipt

VERIFIED={'verified_v1_history','verified_submission_history','verified_snapshot_v1_history'}

def publication_bounds(metadata):
    value=metadata.get('publication_date')
    precision=metadata.get('publication_date_precision') or metadata.get('date_precision') or ('day' if day(value) else None)
    try:
        year=int(str(value)[:4])
        if precision=='year':return date(year,1,1),date(year,12,31),precision
        month=int(str(value)[5:7])
        if precision=='month':return date(year,month,1),date(year,month,calendar.monthrange(year,month)[1]),precision
        exact=day(value)
        if exact:return exact,exact,'day'
    except (ValueError,TypeError):pass
    return None,None,precision

def day(value):
    try:return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:return None

def is_structured_created_only(metadata):
    """Structured OAI created values cannot establish original v1 dates.

    Canonical metadata may retain fields merged from an older API observation.
    An explicit API published claim still matching the current first claim is
    separate evidence; stale API fields cannot validate a different OAI value.
    """
    if (metadata.get('metadata_source')!='arxiv_official_oai_pmh'
            or metadata.get('oai_metadata_prefix')!='arXiv'):
        return False
    versions=metadata.get('version_history') or []
    if isinstance(versions,list) and any(isinstance(v,dict) and v.get('version')=='v1'
                                       and day(v.get('date')) for v in versions):
        return False
    entry=metadata.get('raw_entry')
    published=day(entry.get('published')) if isinstance(entry,dict) else None
    claimed=day(metadata.get('first_submitted_at') or metadata.get('first_submission_date'))
    return not (metadata.get('discovery')=='arxiv_official_api' and published and claimed==published)


def resolve(metadata,previous=None,snapshot_receipt=None):
    previous=previous or {}
    source=metadata.get('metadata_source','')
    versions=metadata.get('version_history') or []
    v1=next((v for v in (versions if isinstance(versions,list) else [])
             if isinstance(v,dict) and v.get('version')=='v1' and day(v.get('date'))),None)
    snapshot_trusted=validated_snapshot_receipt(metadata,snapshot_receipt)
    trusted=v1 and ((source=='arxiv_official_kaggle_snapshot' and snapshot_trusted) or
                    (source!='arxiv_official_kaggle_snapshot' and
                     (metadata.get('oai_metadata_prefix')=='arXivRaw' or source=='arxiv_official_abs_history')))
    incoming=day(v1['date']) if trusted else day(metadata.get('first_submitted_at') or metadata.get('first_submission_date') or metadata.get('created'))
    status=('verified_submission_history' if source=='arxiv_official_abs_history' else 'verified_snapshot_v1_history' if source=='arxiv_official_kaggle_snapshot' else 'verified_v1_history') if trusted else 'unverified_source_claim' if incoming else 'unknown_date'
    proof={'source_url':metadata.get('source_url'),'raw_sha256':metadata.get('raw_sha256'),
           'basis':'explicit_v1_version_history' if trusted else 'source_date_claim_not_independently_verified',
           'source_created_at':metadata.get('source_created_at') or metadata.get('created'),
           'version':v1 if trusted else None,'claimed_first_submitted_at':metadata.get('first_submitted_at')}
    if snapshot_trusted:proof.update(snapshot_asset_id=snapshot_receipt['id'],archive_sha256=snapshot_receipt['archive_sha256'],
        snapshot_verified_at=str(snapshot_receipt['verified_at']),member=snapshot_receipt['member_name'],locator=metadata['metadata_locator'])
    if previous.get('submission_date_status')=='date_conflict_needs_review':
        return {'first':previous.get('first_submitted_at'),'status':'date_conflict_needs_review','evidence':previous.get('submission_date_evidence') or {}}
    if previous.get('submission_date_status') in VERIFIED:
        original=previous.get('first_submitted_at')
        if trusted and incoming and original and incoming!=original:
            return {'first':original,'status':'date_conflict_needs_review',
                    'evidence':{'prior':previous.get('submission_date_evidence'),'incoming':proof,'incoming_date':str(incoming)}}
        if not trusted or (status=='verified_snapshot_v1_history' and previous['submission_date_status']!='verified_snapshot_v1_history'):
            return {'first':original,'status':previous['submission_date_status'],'evidence':previous.get('submission_date_evidence') or {}}
    if is_structured_created_only(metadata):
        proof.update(basis='structured_oai_created_without_explicit_v1_history',metadata_prefix='arXiv')
        if previous.get('first_submitted_at'):
            proof['superseded_weak_date']={
                'first_submitted_at':str(previous['first_submitted_at']),
                'submission_date_status':previous.get('submission_date_status'),
                'evidence':previous.get('submission_date_evidence') or {}}
        elif previous.get('submission_date_status')=='unverified_source_created_date':
            prior=previous.get('submission_date_evidence') or {}
            if prior.get('superseded_weak_date'):
                proof['superseded_weak_date']=prior['superseded_weak_date']
        return {'first':None,'status':'unverified_source_created_date','evidence':proof}
    if incoming is None and previous.get('first_submitted_at'):
        return {'first':previous['first_submitted_at'],'status':previous.get('submission_date_status','unverified_source_claim'),
                'evidence':previous.get('submission_date_evidence') or proof}
    return {'first':incoming,'status':status,'evidence':proof}
