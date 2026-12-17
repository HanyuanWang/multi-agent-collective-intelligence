"""Read-only official distribution metadata and download headers; no bulk body."""
import hashlib,http.client,json,socket,ssl,sys,time
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urljoin,urlsplit,urlunsplit
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import acquisition,store

def head_chain(url,method='HEAD'):
    """Use the app's public-IP validator and provider lock; never send credentials."""
    chain=[]
    for _ in range(6):
        provider,interval=acquisition._provider(url)
        with acquisition._provider_lock(provider) as state_path:
            state=json.loads(state_path.read_text('utf-8')) if state_path.exists() else {}
            delay=float(state.get('next_at',0))-time.time()
            if delay>10:raise acquisition.AcquisitionError('Existing provider cooldown',code='rate_limited',retry_after=int(delay)+1)
            if delay>0:time.sleep(delay)
            parts,address=acquisition.public_target(url);port=parts.port or 443
            conn=http.client.HTTPSConnection(parts.hostname,port,timeout=25,context=ssl.create_default_context())
            conn._create_connection=lambda _addr,timeout=25,source_address=None:socket.create_connection((address,port),timeout,source_address)
            try:
                conn.request(method,urlunsplit(('','',parts.path or '/',parts.query,'')),headers={'User-Agent':'ResearchTechnologyAgent/0.1 (read-only personal research)','Accept-Encoding':'identity'})
                response=conn.getresponse();headers={k.lower():v for k,v in response.getheaders()}
                prefix=response.read(128) if method=='GET' and response.status not in (301,302,303,307,308) else b''
                item={'url':url,'status':response.status,'headers':headers,'body_downloaded':False,'body_prefix_hex':prefix.hex(),'method':method};chain.append(item)
                wait=interval
                if response.status in (403,429,503):wait=max(60,acquisition._retry_delay(headers.get('retry-after','0')))
                state_path.write_text(json.dumps({'next_at':time.time()+wait}),encoding='utf-8')
            finally:conn.close()
        if item['status'] in (301,302,303,307,308) and headers.get('location'):
            url=urljoin(url,headers['location']);continue
        return chain
    raise RuntimeError('Header redirect limit exceeded')

if __name__=='__main__':
    results=[]
    for url in ('https://www.kaggle.com/api/v1/datasets/view/Cornell-University/arxiv',
                'https://www.kaggle.com/api/v1/datasets/list/Cornell-University/arxiv'):
        try:
            response=acquisition.fetch(url,8_000_000)
            row={k:response.get(k) for k in ('url','raw_sha256','raw_path','fetched_at')}
            row['content_type']=response.get('headers',{}).get('content-type')
            try:row['payload']=json.loads(response['body']);row['status']='json_success'
            except ValueError:row.update(status='not_json',body_prefix=response['body'][:250].decode('utf-8',errors='replace'))
        except Exception as exc:
            row={'url':url,'status':'failed','code':getattr(exc,'code',type(exc).__name__),'error':str(exc),'retry_after':getattr(exc,'retry_after',None)}
        results.append(row)
    for url in ('https://www.kaggle.com/api/v1/datasets/download/Cornell-University/arxiv?datasetVersionNumber=310',):
        try:results.append({'url':url,'status':'get_headers_only','chain':head_chain(url,'GET')})
        except Exception as exc:results.append({'url':url,'status':'failed','code':getattr(exc,'code',type(exc).__name__),'error':str(exc),'retry_after':getattr(exc,'retry_after',None)})
    checked=store.timestamp();target=ROOT/'data/acceptance'/('arxiv-official-snapshot-probe-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    result={'checked_at':checked,'official_distribution_link':'https://info.arxiv.org/help/bulk_data.html',
            'dataset':'Cornell-University/arxiv','anonymous':True,'bulk_body_bytes_downloaded':0,'results':results,
            'boundary':'No download/extraction or candidate writes. Signed redirect URLs are only in the local evidence record; no account credentials used.'}
    target.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    short=[]
    for row in results:
        item={k:v for k,v in row.items() if k not in ('payload','chain')}
        if 'payload' in row:
            payload=row['payload'];item['keys']=list(payload) if isinstance(payload,dict) else None
            item['version_fields']={k:v for k,v in payload.items() if any(term in k.lower() for term in ('version','updated','size','bytes','license','files'))} if isinstance(payload,dict) else None
        if 'chain' in row:
            item['chain']=[{'host':urlsplit(h['url']).hostname,'status':h['status'],'body_prefix_hex':h.get('body_prefix_hex'),'method':h.get('method'),'headers':{k:v for k,v in h['headers'].items() if k in ('content-type','content-length','content-disposition','etag','last-modified','x-kaggle-dataset-version','accept-ranges')}} for h in row['chain']]
        short.append(item)
    print(json.dumps({'record':str(target),'results':short},ensure_ascii=False),flush=True)
