"""Expose partial-date omissions without inventing publication days."""
from datetime import date
from calendar import monthrange

def date_interval(raw):
    if not isinstance(raw,str):return None
    try:
        if len(raw)==4:
            year=int(raw);return date(year,1,1),date(year,12,31)
        if len(raw)==7:
            year,month=map(int,raw.split('-'))
            return date(year,month,1),date(year,month,monthrange(year,month)[1])
        if len(raw)==10:
            day=date.fromisoformat(raw);return day,day
    except (ValueError,TypeError):return None
    return None

def coverage_gap(selected,excluded_official_records):
    """Caller supplies excluded official records from the same indexed scope.

    Intervals are for coverage comparisons only; never written as formal dates.
    """
    cutoff=min((date.fromisoformat(p['formal_publication_date']) for p in selected),default=None)
    reasons=[]
    for row in excluded_official_records:
        metadata=row.get('metadata') or {}
        interval=date_interval(metadata.get('publication_date'))
        if interval is None or cutoff is None or interval[1]>=cutoff:
            reasons.append({'paper_id':row.get('id'),'reported_date':metadata.get('publication_date'),
              'reason':'UNRESOLVED_PUBLICATION_DATE_CAN_CHANGE_ORDER'})
    return {'scope':'provided_indexed_official_records','exact_latest_order_proven':not reasons,
      'unresolved_count':len(reasons),'examples':reasons[:20]}
