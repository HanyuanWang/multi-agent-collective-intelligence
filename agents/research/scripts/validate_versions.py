"""Real version/repository/article runs. Uses only the independent local API."""
import json
from acceptance_live import request, main

if __name__ == '__main__':
    assert request('/api/health').get('service') == 'research-technology'
    scopes = [
        {'provider': 'arxiv', 'url': 'https://arxiv.org/abs/1706.03762v7', 'follow_code': False},
        {'provider': 'arxiv', 'url': 'https://arxiv.org/abs/1706.03762v6', 'follow_code': False},
        {'provider': 'github', 'url': 'https://github.com/karpathy/nanoGPT'},
        # This URL was obtained from the actual Apple research homepage hrefs.
        {'provider': 'official', 'url': 'https://machinelearning.apple.com/research/mlx-distributed-inference'},
    ]
    ids = []
    for scope in scopes:
        job = request('/api/jobs', {'mode': 'on_demand', 'scope': scope,
                      'budget': {'max_items': 1, 'max_seconds': 180}})
        ids.append(job['id'])
    print(json.dumps({'job_ids': ids, 'scopes': scopes}, ensure_ascii=False), flush=True)
