"""Read-only actual-service API acceptance; no synthetic production writes."""
import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
BASE='http://127.0.0.1:18790/api'


def get(path):
    with urllib.request.urlopen(BASE+path,timeout=30) as response:
        return json.load(response)


def main():
    assert get('/health')['service']=='research-technology'
    papers=get('/papers?limit=2')
    assert all(row['kind']=='paper' for row in papers['items'])
    repositories=get('/repositories?limit=2')
    assert all(row['kind']=='repository' for row in repositories['items'])
    links=get('/paper-code-links')['items']
    official=next(row for row in links if row['status']=='official_implementation' and row['paper_key']=='arxiv:1706.03762')
    history=get('/paper-code-links/'+official['id']+'/history')['items']
    assert len(history)>=2 and any(row['status']=='official_implementation' for row in history)
    baseline=json.loads((ROOT/'data/acceptance/github-vllm-live-20261103T060122685349Z.json').read_text('utf-8'))
    releases=get('/repositories/'+str(baseline['snapshot']['repository_id'])+'/releases')
    assert len(releases['items'])==109 and len(releases['tags'])==219
    candidate=get('/candidates/'+papers['items'][0]['id'])
    assert candidate['versions'] and candidate['observations']
    coverage=get('/monitor-coverage')
    assert coverage['owned_whitelist']['denominator']==52
    assert coverage['whitelist_monitored']['numerator']==52
    result={'status':'PASS','checked_at':datetime.now(timezone.utc).isoformat(),'base':BASE,
            'paper_metadata_total':papers['total'],'repository_candidate_total':repositories['total'],
            'paper_sample_id':candidate['id'],'paper_sample_url':candidate['canonical_url'],
            'official_link_id':official['id'],'association_history_count':len(history),
            'release_count':len(releases['items']),'tag_count':len(releases['tags']),
            'coverage':coverage,'runtime':json.loads((ROOT/'data/service/runtime.json').read_text('utf-8')),
            'production_mutations':0,'model_calls':0}
    dest=ROOT/'data/acceptance'/('monitor-api-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    with dest.open('x',encoding='utf-8') as out:
        json.dump(result,out,ensure_ascii=False,indent=2)
    print(json.dumps({k:v for k,v in result.items() if k not in ('coverage',)},ensure_ascii=False),flush=True)
    print('record',str(dest),flush=True)


if __name__=='__main__':
    main()
