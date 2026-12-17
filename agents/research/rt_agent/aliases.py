"""Additive URL-to-API-ID repository aliases; never merge people or old records."""
import re
from urllib.parse import urlsplit

from psycopg.types.json import Jsonb
from . import store


def repository_url(value):
    """Normalize only an exact GitHub repository root, not arbitrary nested URLs."""
    try:
        parts = urlsplit(value)
        if parts.scheme not in ('http', 'https') or parts.hostname not in ('github.com', 'www.github.com'):
            return None
        if parts.username or parts.password or parts.port not in (None, 80 if parts.scheme == 'http' else 443):
            return None
        pieces = parts.path.strip('/').split('/')
        if len(pieces) != 2:
            return None
        owner, name = pieces
        if name.lower().endswith('.git'):
            name = name[:-4]
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}', owner) or owner.lower() in ('orgs','topics','search','settings','marketplace'):
            return None
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', name) or name in ('.','..'):
            return None
        return 'https://github.com/' + owner.casefold() + '/' + name.casefold()
    except (ValueError, TypeError, AttributeError):
        return None


def _api_id(row):
    match = re.fullmatch(r'github:([1-9]\d*)', row.get('candidate_key', ''))
    metadata = row.get('metadata') or {}
    identifier = metadata.get('repository_id') or metadata.get('repo_id')
    if row.get('kind') != 'repository' or not match or isinstance(identifier, bool):
        return None
    return match[1] if str(identifier) == match[1] else None


def resolve_repository(conn, canonical_candidate_row):
    """Resolve URL-only observations to a known API ID; return new alias count.

    The caller supplies a persisted connector-produced row, not a user name.
    Exact URL equality is necessary but never sufficient to merge two known IDs.
    Existing bindings and conflicting proposals remain immutable audit records.
    """
    canonical = canonical_candidate_row
    repository_id = _api_id(canonical)
    url = repository_url(canonical.get('canonical_url'))
    if not repository_id or not url:
        return 0
    # Serialize competing proposals for the same URL across all DB connections.
    conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', ('candidate-alias:' + url,))
    variants=[url,url.replace('https:','http:'),url.replace('github.com','www.github.com'),
              url.replace('https:','http:').replace('github.com','www.github.com')]
    variants += [value.replace('github.com/','github.com:'+('443' if value.startswith('https:') else '80')+'/') for value in list(variants)]
    normalized="regexp_replace(rtrim(lower(split_part(split_part(canonical_url,'?',1),'#',1)),'/'),'[.]git$','')"
    unknowns = conn.execute("SELECT * FROM research_candidates WHERE kind='repository' AND candidate_key LIKE 'url:%%' AND "+normalized+'=ANY(%s)', (variants,)).fetchall()
    knowns = conn.execute("SELECT * FROM research_candidates WHERE kind='repository' AND candidate_key LIKE 'github:%%' AND id<>%s AND "+normalized+'=ANY(%s)', (canonical['id'],variants)).fetchall()
    collisions = [row for row in knowns if _api_id(row) and repository_url(row['canonical_url']) == url]
    observation = conn.execute('SELECT source_url,provenance FROM candidate_observations WHERE candidate_id=%s ORDER BY created_at DESC LIMIT 1', (canonical['id'],)).fetchone()
    count = 0
    for unknown in unknowns:
        if repository_url(unknown['canonical_url']) != url:
            continue
        proof = {'canonical_candidate_id': canonical['id'], 'alias_candidate_id': unknown['id'],
                 'repository_id': repository_id, 'canonical_url': url,
                 'source_url': observation['source_url'] if observation else canonical['canonical_url'],
                 'locator': {'field': 'metadata.repository_id'},
                 'quote': str(repository_id),
                 'verification': 'exact_repository_url_and_stable_api_id',
                 'claim_boundary': 'Repository identity only; no official implementation, author, company or IP inference'}
        prior = conn.execute('SELECT * FROM candidate_aliases WHERE alias_candidate_id=%s FOR UPDATE', (unknown['id'],)).fetchone()
        previous = prior['canonical_candidate_id'] if prior else collisions[0]['id'] if collisions else None
        if previous and previous != canonical['id']:
            conn.execute('''INSERT INTO candidate_alias_conflicts(id,alias_candidate_id,existing_canonical_candidate_id,
                proposed_canonical_candidate_id,repository_id,canonical_url,reason,evidence)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                (store.identifier(), unknown['id'], previous, canonical['id'], repository_id, url,
                 'existing_alias_not_retargeted' if prior else 'different_known_api_ids_share_url', Jsonb(proof)))
            continue
        if prior:
            continue
        # A URL observation carrying a different explicit ID is not URL-only evidence.
        observed_id = unknown['metadata'].get('repository_id') or unknown['metadata'].get('repo_id')
        if observed_id and str(observed_id) != repository_id:
            continue
        inserted = conn.execute('''INSERT INTO candidate_aliases(id,alias_candidate_id,canonical_candidate_id,
            repository_id,canonical_url,evidence) VALUES(%s,%s,%s,%s,%s,%s)
            ON CONFLICT(alias_candidate_id) DO NOTHING RETURNING id''',
            (store.identifier(), unknown['id'], canonical['id'], repository_id, url, Jsonb(proof))).fetchone()
        count += bool(inserted)
    return count


def backfill():
    """Add only proven current exact-URL aliases; leave ambiguous/unknown rows."""
    with store.connection() as conn:
        knowns = conn.execute("SELECT * FROM research_candidates WHERE kind='repository' AND candidate_key LIKE 'github:%%' ORDER BY first_seen_at,id").fetchall()
        return sum(resolve_repository(conn, row) for row in knowns)
