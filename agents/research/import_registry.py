"""Static whitelist import. Never executes JavaScript or modifies upstream data."""
import argparse
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL_ARCHIVE = Path(__file__).resolve().parent / 'config/original-20260826'
ARCHIVE = LOCAL_ARCHIVE if LOCAL_ARCHIVE.exists() else ROOT / 'integrations/ai_info_agent/registry/original-20260826'


def parse_categories(text):
    match = re.search(r'\bconst\s+categories\s*=\s*', text)
    if not match:
        raise ValueError('categories declaration missing')
    # Tokenize only the JSON-compatible data subset; reject expressions/functions.
    pattern = re.compile(r'\s+|"(?:\\.|[^"\\])*"|[A-Za-z_$][\w$]*|[\[\]{},:]')
    pos = match.end()
    tokens = []
    depth = 0
    while pos < len(text):
        token = pattern.match(text, pos)
        if not token:
            raise ValueError(f'Unsupported data syntax at {pos}')
        raw = token.group()
        pos = token.end()
        if raw.isspace():
            continue
        if raw in ('[', '{'):
            depth += 1
        elif raw in (']', '}'):
            depth -= 1
        if re.fullmatch(r'[A-Za-z_$][\w$]*', raw) and raw not in ('true', 'false', 'null'):
            if raw not in ('name', 'desc', 'items'):
                raise ValueError('Unsupported identifier: ' + raw)
            raw = json.dumps(raw)
        tokens.append(raw)
        if depth == 0:
            break
    return json.loads(re.sub(r',(?=[}\]])', '', ''.join(tokens)))


def build():
    provenance = json.loads((ARCHIVE / 'sources.json').read_text(encoding='utf-8'))['provenance']
    raw = (ARCHIVE / provenance['archive']).read_bytes()
    if hashlib.sha256(raw).hexdigest() != provenance['sha256']:
        raise ValueError('Archive integrity mismatch')
    categories = parse_categories(raw.decode('utf-8-sig'))
    sources = []
    for category in categories:
        for item in category['items']:
            name, description, url, priority, access, *extra = item
            owned = category['name'][:2] in ('07', '08', '09')
            sources.append(dict(source_id=hashlib.sha256((category['name']+'\n'+url).encode()).hexdigest()[:24],
                name=name, original_url=url, category=category['name'], priority=priority,
                owner_agent='research-technology' if owned else 'other-agent',
                original_config={'category':category['name'],'description':category['desc'],'item':item},
                authorization=access, connector='not_connected', capabilities=[],
                license_boundary='待核验；公开可读不代表允许再分发',
                last_success_at=None, last_failure=None, next_check_at=None,
                original_config_version=provenance, verified_new_entries=[],
                states=dict(registered=True, metadata_searchable=False, fulltext_available=False,
                            structured=False, continuous_updates=False)))
    return dict(provenance=provenance, robotics_exclusion=True, feishu_push=False,
                sources=sources, counts={'registered':len(sources),'research_owned':sum(s['owner_agent']=='research-technology' for s in sources)})

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = build()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation prevents accidental replacement of previous state.
    with args.output.open('x', encoding='utf-8') as target:
        json.dump(result, target, ensure_ascii=False, indent=2)
    print(json.dumps(result['counts']))
