"""Idempotent monitors for the complete owned whitelist and an open candidate lane."""
import json
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
BASE = 'http://127.0.0.1:18790/api'
CATEGORIES = ['cs.AI','cs.CL','cs.CV','cs.LG','cs.NE','cs.IR','stat.ML']


def api(path, body=None):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=25) as response:
        return json.load(response)


def main():
    assert api('/health')['service'] == 'research-technology'
    registered = []

    def add(name, provider, config, source_id=None, interval=86400):
        row = api('/monitors', {'name': name, 'provider': provider, 'config': config,
                               'source_id': source_id, 'interval_seconds': interval})
        registered.append({k: row[k] for k in ('id','name','provider','source_id')})

    # Positive acceptance target first; it is a user-provided repository, not an invented organization.
    add('agents-radar版本与技术文档', 'github_repository', {'url': 'https://github.com/duanyytop/agents-radar', 'max_documents': 2}, interval=21600)
    add('指定论文版本轮询', 'arxiv_api', {'ids': ['1706.03762'], 'fulltext_policy': {'enabled': False}}, interval=86400)
    add('AI智能体主题', 'arxiv_api', {'query': 'all:agent', 'categories': ['cs.AI','cs.CL'], 'lookback_hours': 72,
                                      'fulltext_policy': {'enabled': True, 'keywords': ['agent','reasoning','evaluation'], 'max_per_cycle': 1}})
    for category in CATEGORIES:
        add(category + ' 官方RSS', 'arxiv_rss', {'categories': [category], 'fulltext_policy': {'enabled': False}})
        add(category + ' API版本更新', 'arxiv_api', {'categories': [category], 'lookback_hours': 72,
                                                   'fulltext_policy': {'enabled': False}})
    sources = api('/sources')['items']
    for source in sorted(sources, key=lambda row: row['priority']):
        if source['owner_agent'] != 'research-technology':
            continue
        original = source['original_url']
        parts = urlsplit(original)
        if source['category'].startswith('09'):
            # Original author search query is a lead, not an identity verification.
            query = parse_qs(parts.query).get('query', [source['name']])[0]
            if ':' in query:
                author_query = query
            else:
                author_query = 'au:"' + query.replace('"','') + '"'
            add(source['name'] + '（身份待核验）', 'arxiv_api', {'query': author_query, 'lookback_hours': 72,
                'original_url': original, 'fulltext_policy': {'enabled': False}}, source['source_id'])
        elif parts.hostname == 'github.com' and len(parts.path.strip('/').split('/')) == 1:
            add(source['name'] + ' 官方入口组织仓库', 'github_organization', {'organization': parts.path.strip('/'),
                'url': original, 'organization_evidence': {'source_url': original, 'source_id': source['source_id']},
                'watch_discovered_repositories': True, 'fulltext_policy': {'enabled': False}}, source['source_id'])
        else:
            add(source['name'] + ' 科研发布', 'official_publications', {'url': original, 'publication_pages': 4,
                'priority': source['priority'], 'fulltext_policy': {'enabled': False}}, source['source_id'])
    # An explicit candidate lane; not restricted to famous institutions or star counts.
    for query in ('agent evaluation in:description', 'LLM inference in:description'):
        add(query, 'github_search', {'query': query, 'discovery_days': 3, 'fulltext_policy': {'enabled': False}}, interval=21600)
    result = {'configured_at': datetime.now(timezone.utc).isoformat(), 'monitors': registered,
              'owned_whitelist': sum(row['source_id'] is not None for row in registered), 'categories': CATEGORIES,
              'bounds': 'Daily metadata discovery; fulltext independently selected after all metadata is saved'}
    target = ROOT / 'data/acceptance' / ('monitor-config-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    with target.open('x', encoding='utf-8') as output:
        json.dump(result, output, ensure_ascii=False, indent=2)
    print(json.dumps({'monitors': len(registered), 'owned_whitelist': result['owned_whitelist'], 'record': str(target)}))


if __name__ == '__main__':
    main()
