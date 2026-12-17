"""Optional user-owned search endpoint. Results remain unverified candidates."""
import json, os
from urllib.request import Request, urlopen
from urllib.parse import urlsplit

def configured_search(query, limit=5, env=None, opener=urlopen):
    env = os.environ if env is None else env
    endpoint = env.get('RT_SEARCH_API_URL', '').strip()
    if not endpoint:
        return None
    parsed = urlsplit(endpoint)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('RT_SEARCH_API_URL must be an HTTPS endpoint without credentials')
    if not query.strip() or len(query) > 500 or not 1 <= limit <= 8:
        raise ValueError('Invalid search request')
    body = json.dumps({'query': query, 'limit': limit}).encode()
    headers = {'Content-Type': 'application/json'}
    token = env.get('RT_SEARCH_API_KEY', '')
    if token:
        headers['Authorization'] = 'Bearer ' + token
    with opener(Request(endpoint, data=body, headers=headers, method='POST'), timeout=10) as response:
        raw = response.read(131073)
    if len(raw) > 131072:
        raise ValueError('Search response too large')
    payload = json.loads(raw)
    if not isinstance(payload, dict) or not isinstance(payload.get('results'), list):
        raise ValueError('Search response requires results array')
    results = []
    for row in payload['results'][:limit]:
        if not isinstance(row, dict):
            continue
        url = str(row.get('url') or '')
        part = urlsplit(url)
        if part.scheme not in {'https', 'http'} or not part.hostname or part.username or part.password:
            continue
        results.append({'url': url, 'title': str(row.get('title') or '')[:300],
                        'snippet': str(row.get('snippet') or '')[:1000],
                        'provenance': 'configured_provider_candidate_not_verified_fact'})
    return {'query': query, 'results': results, 'provider': 'configured_external_search',
            'status': 'succeeded' if results else 'inconclusive_empty'}

def author_startup_search(name, identity, env=None, search=configured_search):
    """Two bounded queries; source links are candidates until independently reviewed."""
    receipts = []
    for query in (f'"{name}" founder AI startup', f'"{name}" cofounder company university'):
        result = search(query, 5, env=env)
        if result is None:
            return None
        receipts.append(result)
    return {'identity': identity, 'search_receipts': receipts,
            'source_candidates': [item for receipt in receipts for item in receipt['results']][:10]}

def source_envelope(name, identity, env=None, search=configured_search):
    """Bounded text for the existing semantic reviewer; no source claim is accepted here."""
    found = author_startup_search(name, identity, env=env, search=search)
    if found is None:
        return None
    sources = [{'title': x['title'], 'url': x['url'], 'snippet': x['snippet']}
               for x in found['source_candidates']]
    return {'prompt_context': json.dumps(sources, ensure_ascii=False)[:12000],
            'search_receipts': found['search_receipts']}
