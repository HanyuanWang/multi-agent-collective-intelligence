"""Reuse genuine already-downloaded baseline assets, not fabricated observations."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'),str(ROOT.parent / '.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from psycopg.types.json import Jsonb
from rt_agent import monitor_store as ms, store


def main():
    source = ROOT / 'data/acceptance/github-vllm-live-20261103T060122685349Z.json'
    raw = json.loads(source.read_text('utf-8'))
    if raw.get('synthetic') is not False or not raw.get('snapshot', {}).get('coverage', {}).get('release_history_complete'):
        raise RuntimeError('Incomplete or synthetic baseline cannot be imported as source evidence')
    snapshot = raw['snapshot']
    monitor = ms.register('vLLM开源推理引擎版本', 'github_repository', {'url': snapshot['source_url'], 'max_documents': 1}, 21600)
    job_id = store.identifier()
    scope = {'provider': 'github_repository', 'monitor_id': monitor['id'], 'url': snapshot['source_url'],
             'validation_type': 'import_existing_actual_baseline', 'source_record': source.name,
             'source_acquired_at': raw['checked_at'], 'no_new_network_check': True}
    store.one("INSERT INTO research_jobs(id,mode,status,stage,scope,budget) VALUES(%s,'on_demand','completed','baseline_import',%s,%s) RETURNING id",
              (job_id,Jsonb(scope),Jsonb({'max_items':1,'max_seconds':60})))
    job = store.job(job_id)
    item = {'url': snapshot['source_url'], 'title': snapshot['full_name'], 'kind': 'repository',
            'metadata': {key: snapshot.get(key) for key in ('repository_id','commit_sha','description','created_at','pushed_at','archived','license')}}
    saved = ms.save_page(job, {'candidates':[item], 'coverage':{'source_record':source.name,'source_acquired_at':raw['checked_at'],'no_new_network_check':True}})
    sid = ms.save_snapshot(job, 'github:' + str(snapshot['repository_id']), snapshot['source_url'], snapshot,
                           [{'event_type':'imported_real_baseline', 'version':snapshot['commit_sha'],
                             'evidence':{'source_record':source.name,'raw_responses':snapshot['raw_responses']},
                             'payload':{'source_acquired_at':raw['checked_at'],'releases':len(snapshot['releases']),
                                        'tags':len(snapshot['tags']),'not_new_external_update':True}}])
    replay_path = ROOT / 'data/acceptance/github-release-replay-20261103T060305700159Z.json'
    replay = json.loads(replay_path.read_text('utf-8'))
    with store.connection() as conn:
        for event in replay['events']:
            ms.add_event(conn, 'historical_release_replay', 'github:' + str(snapshot['repository_id']), job_id, monitor['id'],
                         event['source_url'], event['version'], event['evidence'],
                         dict(event['payload'], validation_type='actual_release_history_replay',
                              live_after_baseline_change_observed=False), snapshot_id=sid,
                         event_key=ms.digest(['actual_history_replay',event['event_key']]))
    store.event(job_id,'baseline_import','imported_real_baseline','复用已取得的真实固定版本及发布历史，不冒充新的在线检查',
                {'snapshot_id':sid,'source_acquired_at':raw['checked_at'],'candidate_id':saved[0]['candidate_id']})
    result = {'job_id':job_id,'monitor_id':monitor['id'],'snapshot_id':sid,'candidate_id':saved[0]['candidate_id'],
              'source_url':snapshot['source_url'],'release_count':len(snapshot['releases']),'tag_count':len(snapshot['tags']),
              'not_new_network_poll':True}
    target = ROOT / 'data/acceptance' / ('baseline-import-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    with target.open('x',encoding='utf-8') as out:
        json.dump(result,out,ensure_ascii=False,indent=2)
    print(json.dumps(result),flush=True)


if __name__=='__main__':
    main()
