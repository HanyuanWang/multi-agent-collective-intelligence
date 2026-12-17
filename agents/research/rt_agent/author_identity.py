"""Conservative identity evidence checks. Names retrieve candidates, never merge people."""
import hashlib
import re
import unicodedata
import uuid
from datetime import datetime
from urllib.parse import urlsplit


def name_key(value):
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def new_author_id():
    return str(uuid.uuid4())


def evidence(value):
    result = dict(value)
    url = urlsplit(result['source_url'])
    if url.scheme != 'https' or not url.hostname or url.username or url.password:
        raise ValueError('Explicit HTTPS evidence URL required')
    checked = datetime.fromisoformat(result['checked_at'].replace('Z', '+00:00'))
    if checked.tzinfo is None:
        raise ValueError('Evidence timestamp requires timezone')
    text, quote = result['snapshot_text'], result['quote']
    if not isinstance(text, str) or not isinstance(quote, str) or not quote.strip() or quote not in text:
        raise ValueError('Quote must occur verbatim in preserved source text')
    digest = hashlib.sha256(text.encode('utf-8')).hexdigest()
    if result.get('source_sha256') not in (None, digest):
        raise ValueError('Source digest mismatch')
    result['source_sha256'] = digest
    return result


def assess_binding(name, aliases, position, paper, profile):
    """Review one supplied source snapshot, not an automatic claim of network retrieval.

    Confirmation requires a previously reviewed official-person source, its exact
    publication reference, and agreement with the original ordered paper byline.
    Other papers by the same name do not inherit confirmation.
    """
    source = evidence(profile)
    names = {name_key(n) for n in [name, *aliases] if n}
    authors = paper.get('authors') or []
    reasons = []
    if type(position) is not int or not 1 <= position <= len(authors):
        reasons.append('invalid_byline_position')
    else:
        author = authors[position - 1]
        author = author.get('name', '') if isinstance(author, dict) else author
        if not isinstance(author, str) or name_key(author) not in names:
            reasons.append('paper_byline_mismatch')
    if source.get('source_claim_type') != 'official_person_profile' or source.get('source_review_status') != 'reviewed':
        reasons.append('official_person_source_not_reviewed')
    text = name_key(source['snapshot_text'])
    if not any(re.search(r'(?<!\w)' + re.escape(n) + r'(?!\w)', text) for n in names):
        reasons.append('person_name_missing_from_source')
    # Exact identifier references only; a shared keyword or abbreviated title is insufficient.
    identifiers = [paper.get('doi'), paper.get('arxiv_id')]
    identifiers = [re.sub(r'v\d+$', '', str(v).lower()) for v in identifiers if v]
    title = name_key(paper.get('title') or '')
    reference = any(re.search(r'(?<![\w.])' + re.escape(v) + r'(?:v\d+)?(?![\w.])', text) for v in identifiers)
    if not reference and not (len(title) >= 25 and title in text):
        reasons.append('exact_paper_reference_missing')
    if not paper.get('paper_id') or not paper.get('source_version_id'):
        reasons.append('paper_identity_or_version_missing')
    return {'status': 'confirmed' if not reasons else 'needs_review', 'reasons': reasons,
            'author_position': position, 'paper_id': paper.get('paper_id'),
            'source_sha256': source['source_sha256'], 'rule_version': 'author-identity-1'}
