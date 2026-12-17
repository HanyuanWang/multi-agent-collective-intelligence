"""Weekly scholar candidate selection. No network or database side effects."""
from datetime import date
FORMAL={'published_journal','published_conference','published','journal_article','conference_paper'}
BACKGROUND={'china_education','china_employment','china_research_affiliation'}

def select_candidates(papers, people, target=20, today=None):
    if not 1 <= target <= 20: raise ValueError('target must be 1..20')
    today=today or date.today()
    accepted=[]; excluded=[]
    for paper in papers:
        pid=paper.get('paper_id')
        proof=paper.get('formal_date_evidence') or {}
        raw=paper.get('formal_publication_date')
        reason=None
        if not pid: reason='PAPER_ID_MISSING'
        elif paper.get('publication_status') not in FORMAL: reason='FORMAL_PUBLICATION_UNVERIFIED'
        elif not proof.get('url') or proof.get('status') not in {'verified','source_supported'}: reason='FORMAL_DATE_EVIDENCE_MISSING'
        try:
            when=date.fromisoformat(raw) if isinstance(raw,str) and len(raw)==10 else None
        except ValueError: when=None
        if reason is None and (when is None or when>today):reason='FORMAL_DATE_INVALID'
        if reason:excluded.append({'paper_id':pid,'reason':reason});continue
        accepted.append((when,str(pid),paper))
    accepted.sort(key=lambda x:(-x[0].toordinal(),x[1]))
    selected=[];seen=set()
    for when,pid,paper in accepted:
        proof=paper['formal_date_evidence']
        for position,aid in enumerate(paper.get('author_ids') or [],1):
            if not aid or aid in seen:continue
            person=people.get(aid,{})
            evidence=person.get('background_evidence') or {}
            if person.get('identity_status')!='confirmed':reason='IDENTITY_UNCERTAIN'
            elif evidence.get('basis') not in BACKGROUND or not evidence.get('url') or evidence.get('status') not in {'verified','source_supported'}:reason='BACKGROUND_UNVERIFIED'
            elif person.get('complete') and person.get('evidence_unchanged'):reason='CURRENT_PROFILE_REUSED'
            else:reason=None
            seen.add(aid)
            if reason:excluded.append({'author_id':aid,'paper_id':pid,'reason':reason});continue
            selected.append({'author_id':aid,'paper_id':pid,'formal_publication_date':when.isoformat(),'author_position':position,'formal_date_evidence':proof,'background_evidence':evidence,'resume_checkpoint':person.get('resume_checkpoint')})
            if len(selected)==target:return {'selected':selected,'excluded':excluded,'target':target,'shortfall':0}
    return {'selected':selected,'excluded':excluded,'target':target,'shortfall':max(0,target-len(selected))}
