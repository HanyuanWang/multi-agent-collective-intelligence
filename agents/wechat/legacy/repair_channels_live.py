"""Execute and verify channel repair against the real local PostgreSQL queue."""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import argparse,hashlib,json,time
from datetime import datetime,timezone
import httpx
import wi_db as db

OUT=ROOT/'acceptance/channel-repair'


def stamp():return datetime.now(timezone.utc).isoformat()


def checkpoint_hashes():
    rows=db.rows("SELECT id,payload FROM jobs WHERE kind IN ('history_backfill','history_month','scope_incremental')")
    return {r['id']:hashlib.sha256(json.dumps(r['payload'],sort_keys=True,default=str).encode()).hexdigest() for r in rows}


def prepare():
    OUT.mkdir(parents=True,exist_ok=True)
    before=checkpoint_hashes()
    db.migrate()
    from wi_recovery import initialize_channels
    result=initialize_channels()
    after=checkpoint_hashes()
    changed=[key for key,value in before.items() if after.get(key)!=value]
    if changed:raise RuntimeError('Original history payload changed during routing repair')
    from wi_channels import status_rows
    report={'observed_at':stamp(),'result':result,'history_checkpoint_count':len(before),
            'checkpoint_payloads_unchanged':not changed,'checkpoint_hashes':before,'channels':status_rows(),
            'legacy_budget':db.rows('SELECT key,value,updated_at FROM runtime_state WHERE key LIKE %s',('public-request-budget:%',))}
    (OUT/'prepared.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    print(json.dumps({'history_checkpoint_count':len(before),'checkpoint_payloads_unchanged':not changed,
          'resume':result['resume'],'channels':[{k:c.get(k) for k in ('channel_id','state','used_today','remaining')} for c in report['channels']]},ensure_ascii=False,default=str))


def submit_samples():
    with httpx.Client(trust_env=False,timeout=90,headers={'X-Local-Request':'1'}) as client:
        response=client.post('http://127.0.0.1:18780/api/submit',json={
          'urls':['https://www.hongshan.com/article/xiaohongshu-opens-imagination/'],
          'source_kind':'official','store_content':True,'refresh':True})
        response.raise_for_status();official=response.json()['jobs'][0]
        member=db.one('SELECT id FROM scope_members WHERE stable_id=%s AND account_name=%s LIMIT 1',('MP_WXS_1304308441','极客公园'))
        path=OUT/'authorized-existing-archive-intake.json'
        with path.open('rb') as stream:
            response=client.post('http://127.0.0.1:18780/api/archives/directory',
              files={'file':(path.name,stream,'application/json')},data={'account_id':member['id'],
              'storage_authorized':'true','permission_reason':'用户此前本人授权会话保存的本机合法归档；按本次第六条继续本地投研处理，不声明再分发权'})
        response.raise_for_status();archive=response.json()
    report={'submitted_at':stamp(),'official_job_id':official['id'],'official_url':official['payload']['url'],
            'archive':archive,'we_read_live_requests_sent':0}
    (OUT/'submitted-real-work.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    print(json.dumps({'official_job_id':official['id'],'archive_discovered':archive['discovered'],
                     'archive_body_jobs':archive['body_job_ids'],'we_read_live_requests_sent':0},ensure_ascii=False))


def verify():
    submitted=json.loads((OUT/'submitted-real-work.json').read_text('utf-8'))
    ids=[submitted['official_job_id'],*submitted['archive']['body_job_ids']]
    rows=db.rows('SELECT * FROM jobs WHERE id=ANY(%s)',(ids,))
    pending=[r['id'] for r in rows if r['status'] in ('queued','running','retry_wait')]
    articles=[]
    for job in rows:
        aid=job['result'].get('article_id')
        article=db.one('SELECT * FROM articles WHERE id=%s',(aid,)) if aid else None
        receipt={k:job[k] for k in ('id','kind','status','business_state','channel_id','blocked_state','network_attempts','error','updated_at')}
        receipt['result']=job['result']
        if job['kind']=='acquire' and aid:
            event=db.one('''SELECT evidence,created_at FROM channel_events WHERE channel_id=%s
                AND evidence->>'article_id'=%s AND created_at>=%s AND created_at<=%s
                ORDER BY created_at DESC LIMIT 1''',(job['channel_id'],aid,job['created_at'],job['updated_at']))
            if event:receipt['actual_transport_event']=event
        if article:
            doc=article['document']
            receipt['article']={k:article[k] for k in ('id','title','url','source_kind','integrity_status','version','collected_at','last_checked_at')}
            receipt['article'].update(characters=len(doc.get('markdown','')),paragraphs=len(doc.get('paragraphs',[])),
                 acquisition_method=doc.get('acquisition_method') or doc.get('metadata',{}).get('provider'),
                 http_status=doc.get('metadata',{}).get('http_status'),response_type=doc.get('metadata',{}).get('content_type'),
                 content_hash=article['content_hash'],storage_authorized=doc.get('metadata',{}).get('content_storage_allowed'))
            (OUT/('actual-article-'+article['id']+'.json')).write_text(json.dumps(doc,ensure_ascii=False,indent=2),encoding='utf-8')
        articles.append(receipt)
    prepared=json.loads((OUT/'prepared.json').read_text('utf-8'))
    current=checkpoint_hashes()
    unchanged=all(current.get(key)==value for key,value in prepared['checkpoint_hashes'].items())
    from wi_channels import status_rows
    report={'observed_at':stamp(),'pending_sample_jobs':pending,'actual_receipts':articles,'channels':status_rows(),
        'original_history_checkpoints_preserved':unchanged,'history_checkpoints_checked':len(prepared['checkpoint_hashes']),
        'remaining_history_coverage':db.rows('SELECT status,count(*) AS n FROM history_coverage GROUP BY status'),
        'queue':db.rows('SELECT kind,status,blocked_state,count(*) AS n FROM jobs GROUP BY kind,status,blocked_state'),
        'known_article_states':db.rows('SELECT source_kind,integrity_status,count(*) AS n FROM articles WHERE duplicate_of IS NULL GROUP BY source_kind,integrity_status'),
        'verification_hold':json.loads((ROOT/'runtime/weread/request_pause.json').read_text('utf-8')),
        'background_deployment':json.loads((ROOT/'runtime/deployment.json').read_text('utf-8-sig')),
        'history_full_scope_complete':False,'independent_quality_verified':False}
    (OUT/'actual-repair-results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    print(json.dumps({'pending_sample_jobs':len(pending),'actual_receipts':articles,
        'original_history_checkpoints_preserved':unchanged,'channels':[{k:c.get(k) for k in ('channel_id','state','used_today','remaining','retry_at')} for c in report['channels']]},ensure_ascii=False,default=str))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('mode',choices=['prepare','submit','verify'])
    {'prepare':prepare,'submit':submit_samples,'verify':verify}[parser.parse_args().mode]()
