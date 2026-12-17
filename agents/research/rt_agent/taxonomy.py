"""Evidence-bearing, extensible metadata labels; no keyword-based rejection.

Rules prioritize work and expose literal matching spans. They are not a semantic
technical analysis. An unmatched cross-disciplinary paper remains undetermined.
Core categories, including cs.RO/cs.MA, are indexed independent of rule matches.
"""
import json
import re
from functools import lru_cache
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[1] / 'config/technology_taxonomy.json'


@lru_cache(maxsize=1)
def taxonomy():
    return json.loads(CONFIG.read_text('utf-8-sig'))


def _pattern(term):
    # English terms match boundaries so `agent` does not classify `reagent`.
    pattern = re.escape(term)
    if re.search('[A-Za-z0-9]', term) and not re.search('[\u4e00-\u9fff]', term):
        pattern = r'(?<![A-Za-z0-9])' + pattern + r'(?![A-Za-z0-9])'
    return re.compile(pattern, re.I)


def _span(fields, terms, source):
    for field, text in fields:
        for term in terms:
            match = _pattern(term).search(text)
            if match:
                return {'source_url': source, 'field': field, 'quote': match.group(),
                        'char_start': match.start(), 'char_end': match.end(),
                        'rule_term': term, 'claim_type': 'author_metadata',
                        'content_layer': 'metadata', 'fulltext_evidence': False}
    return None


def classify(metadata):
    if not isinstance(metadata, dict):
        raise TypeError('metadata must be an object')
    outer = metadata
    nested = metadata.get('metadata')
    data = dict(nested) if isinstance(nested, dict) else dict(metadata)
    if outer.get('title'):
        data['title'] = outer['title']
    source = data.get('source_url') or outer.get('canonical_url') or outer.get('url')
    if not source and data.get('arxiv_id'):
        source = 'https://arxiv.org/abs/' + str(data['arxiv_id'])
    fields = [(key, data[key]) for key in ('title', 'abstract') if isinstance(data.get(key), str)]
    raw_categories = data.get('categories') or []
    if isinstance(raw_categories, str):
        raw_categories = raw_categories.replace(',', ' ').split()
    categories = [c.get('term') if isinstance(c, dict) else c for c in raw_categories]
    categories = [c for c in categories if isinstance(c, str)]
    config = taxonomy()
    core = sorted(set(categories) & set(config['core_categories']))
    direct_ai = _span(fields, config['ai_context_keywords'], source)
    strong_matches = {}
    for family in config['families']:
        for child in family['children']:
            proof = _span(fields, child.get('keywords', []), source)
            if proof:
                strong_matches[family['id'] + '.' + child['id']] = proof
    ai_context = bool(core or direct_ai or strong_matches)
    labels = []
    for family in config['families']:
        for child in family['children']:
            identifier = family['id'] + '.' + child['id']
            proof = strong_matches.get(identifier) or _span(fields, child.get('context_keywords', []), source)
            if proof:
                labels.append({'id': identifier, 'path': [family['id'], child['id']],
                               'path_labels': [family['label'], child['label']], 'label': child['label'],
                               'basis': proof, 'status': 'metadata_rule_match' if ai_context else 'candidate_domain_match',
                               'semantic_review_complete': False})
    relevance = 'core_in_scope' if core else 'matched_ai' if ai_context else 'undetermined'
    return {'labels': labels, 'relevance': relevance, 'rule_version': config['rule_version'],
            'core_categories': core, 'cross_categories': sorted(set(categories) & set(config['cross_categories'])),
            'scope_basis': {'category_membership': core, 'explicit_ai_span': direct_ai,
                            'keyword_absence_is_exclusion': False},
            'classification_status': 'metadata_rules_pending_semantic_review' if labels else 'pending_semantic_review',
            'analysis_complete': False, 'robotics_included': True,
            'boundary': 'Literal title/abstract labels; missing keywords never imply irrelevance. No fulltext analysis or importance judgment.'}
