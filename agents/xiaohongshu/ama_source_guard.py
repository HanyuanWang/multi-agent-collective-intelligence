"""Validate the visible source before attributing public cards to a task."""
from urllib.parse import urlsplit,parse_qs

def is_unavailable_redirect(url):
    p=urlsplit(url or '')
    return p.hostname in ('www.xiaohongshu.com','www.rednote.com') and p.path.rstrip('/')=='/explore' and parse_qs(p.query).get('source')==['404']

def validate_source(kind,requested_url,observed_url):
    requested=urlsplit(requested_url or '');observed=urlsplit(observed_url or '')
    if is_unavailable_redirect(observed_url):raise ValueError('SOURCE_UNAVAILABLE_404_REDIRECT')
    if observed.scheme!='https' or observed.hostname not in ('www.xiaohongshu.com','www.rednote.com'):
        raise ValueError('SOURCE_PAGE_MISMATCH')
    if kind=='keyword':
        normal=lambda x:' '.join(x.split()).casefold()
        expected=parse_qs(requested.query).get('keyword',[''])[0]
        actual=parse_qs(observed.query).get('keyword',[''])[0]
        if observed.path.rstrip('/')!='/search_result' or not expected or normal(expected)!=normal(actual):
            raise ValueError('SOURCE_QUERY_MISMATCH')
    elif kind=='account':
        expected=requested.path.rstrip('/').split('/')
        actual=observed.path.rstrip('/').split('/')
        if len(expected)!=4 or expected[1:3]!=['user','profile'] or actual!=expected:
            raise ValueError('SOURCE_ACCOUNT_MISMATCH')
    else:raise ValueError('UNSUPPORTED_SOURCE_KIND')
