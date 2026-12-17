from datetime import date, datetime, timedelta
import re


def publication_day(shown, observed):
    """Resolve only day-precision labels; retain the original label in evidence."""
    text = shown.strip()
    now = datetime.fromisoformat(observed) if isinstance(observed, str) else observed
    if now.tzinfo is None:
        raise ValueError('observed_at must include timezone')
    from zoneinfo import ZoneInfo
    now = now.astimezone(ZoneInfo('Asia/Shanghai'))
    match = re.fullmatch(r'(20\d{2})[-年/.](\d{1,2})[-月/.](\d{1,2})日?(?:\s+\d{1,2}:\d{2})?', text)
    if match:
        try:
            return date(*map(int, match.groups())), 'DISPLAYED_DATE'
        except ValueError:
            return None, 'INVALID_DATE'
    days = {'今天': 0, '昨天': 1, '前天': 2}
    if text in days:
        return now.date() - timedelta(days=days[text]), 'RELATIVE_DAY'
    match = re.fullmatch(r'(\d+)天前', text)
    if match:
        return now.date() - timedelta(days=int(match[1])), 'RELATIVE_DAY'
    # Months, years, minutes and hours do not establish an unambiguous day.
    return None, 'DATE_UNCONFIRMED'


def filter_rows(rows, account, start, end, observed, discovery_url):
    start, end = date.fromisoformat(str(start)), date.fromisoformat(str(end))
    if start > end:
        raise ValueError('Invalid date window')
    items, decisions = [], []
    counts = dict(visible_results=len(rows), exact_name_results=0, in_range=0,
                  out_of_range=0, date_unconfirmed=0)
    for row in rows:
        parts = [s.strip() for s in row.get('source', '').splitlines() if s.strip()]
        if not parts or parts[0] != account:
            continue
        counts['exact_name_results'] += 1
        shown = parts[-1] if len(parts) > 1 else ''
        day, basis = publication_day(shown, observed)
        status = 'date_unconfirmed' if day is None else ('in_range' if start <= day <= end else 'out_of_range')
        counts[status] += 1
        decisions.append(dict(url=row['url'], displayed_date=shown, date_basis=basis,
                              resolved_date=day.isoformat() if day else None, decision=status))
        if status != 'in_range':
            continue
        items.append(dict(title=row['title'], original_url=row['url'], source_account=account,
                          published_at=day.isoformat(), displayed_date=shown,
                          date_basis=basis, date_observed_at=str(observed),
                          discovery_url=discovery_url, snippet=row.get('snippet', '')))
    return items, counts, decisions
