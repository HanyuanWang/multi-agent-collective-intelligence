"""Verified frozen-HTML document jobs; no external requests or template bypass."""
from __future__ import annotations
import argparse,copy,hashlib,json,sys
from collections import Counter
from contextlib import contextmanager
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from bs4 import BeautifulSoup
import wi_db as db
import wi_article_quality as q
import wi_worker as worker
from wi_channels import CURRENT_JOB,sanitize
from wi_acquisition import PUBLIC_RESPONSE_ROOT

PARSER_SHA='27a64f94b2f937343d95f079c2d665c7c15e176618b1af065b3c9b6411a37b42'
CANDIDATE_SHA='64b450cdf67ba9547860731165df6b3dc183b17462254de134fa55102477981e'
QUALITY_SHA='ac77cd2bbc26c6a1ec41436ec1a36650e8c1af4e04d824f681dfb2578e62c3c2'

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def dump(path,value):
    path=Path(path)
    if path.exists():raise FileExistsError(path)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str),'utf-8')

def check_source():
    if sha(ROOT/'wi_acquisition.py')!=PARSER_SHA:raise ValueError('Frozen parser changed')
    if sha(ROOT/'wi_article_quality.py')!=QUALITY_SHA:raise ValueError('Frozen quality policy changed')

def usable(row):return q.assess_article(row)['text_complete']

def prepare_document(item,current,version):
    old=current['document'];oldmeta=old.get('metadata',{})
    if current['version']!=item['baseline_version'] or current['content_hash']!=item['prior_content_hash']:
        raise ValueError('Current version/hash changed')
    if q.digest(old)!=q.digest(version['document']) or version['content_hash']!=item['prior_content_hash']:
        raise ValueError('Immutable source does not match current prior document')
    if oldmeta.get('http_status')!=200 or oldmeta.get('content_storage_allowed') is not True:
        raise ValueError('Original public HTTP200/storage evidence unavailable')
    doc=copy.deepcopy(item['document']);meta=doc.setdefault('metadata',{})
    if q.url_key(doc['url'])!=q.url_key(current['url']):raise ValueError('Candidate source URL changed')
    path=Path(meta.get('public_response_path') or '').resolve()
    if not path.is_relative_to(PUBLIC_RESPONSE_ROOT.resolve()) or not path.is_file():raise ValueError('Stored public archive missing')
    raw=path.read_bytes();raw_hash=hashlib.sha256(raw).hexdigest()
    if raw_hash!=item['raw_sha256'] or raw_hash!=oldmeta.get('response_sha256'):raise ValueError('Actual public archive SHA mismatch')
    if hashlib.sha256(doc.get('markdown','').encode()).hexdigest()!=doc.get('content_hash'):
        raise ValueError('Candidate actual body hash mismatch')
    original_date=current.get('published_at');parsed_date=doc.get('published_at');date_added=None
    if not original_date and parsed_date:
        evidence=meta.get('published_at_evidence') or {}
        if not evidence.get('selector') or not evidence.get('value'):raise ValueError('New date lacks actual DOM selector/quote')
        html=raw.decode(meta.get('response_encoding') or 'utf-8','strict')
        node=BeautifulSoup(html,'html.parser').select_one(evidence['selector'])
        if node is None or node.get_text(' ',strip=True)!=evidence['value']:raise ValueError('New date quote absent from archived DOM')
        if datetime.strptime(evidence['value'],'%B %d, %Y').date().isoformat()!=str(parsed_date):
            raise ValueError('Visible date quote does not support candidate date')
        date_added={'old_value':None,'new_value':parsed_date,'evidence':evidence,'response_sha256':raw_hash}
    else:doc['published_at']=original_date
    for key in ('title','url','source_kind','publisher'):doc[key]=current.get(key)
    doc['acquisition_method']='public_snapshot_reparse';doc['allow_model']=False
    for key in ('content_storage_allowed','permission_state','authenticated_read','account_identity_verified'):
        if key in oldmeta:meta[key]=oldmeta[key]
        else:meta.pop(key,None)
    meta.update(http_status=None,content_type='application/x-local-public-html-reparse',provider='public_snapshot_reparse',
        request_sent=False,network_requests=0,offline_snapshot_reparse=True,observed_at=datetime.now(timezone.utc).isoformat(),
        public_response_path=str(path),raw_evidence_path=str(path),response_sha256=raw_hash)
    meta['original_http_evidence']={'url':old['url'],'http_status':200,'content_type':oldmeta.get('content_type'),
        'response_sha256':raw_hash,'response_observed_at':old.get('collected_at'),'response_archive_path':str(path),
        'scope':'historical_response_not_current_request'}
    meta['offline_reparse']={**meta.get('offline_reparse',{}),'source_article_id':current['id'],
        'source_version':version['version'],'source_content_hash':version['content_hash'],
        'source_document_hash':q.digest(old),'parser_source_sha256':PARSER_SHA,'network_requests':0}
    if date_added:meta['publication_date_correction']=date_added
    probe={**current,'document':doc,'version':current['version']+1,'integrity_status':doc['integrity_status'],'analysis_allowed':doc['analysis_allowed']}
    proof=q.validate_offline_source_response(probe,[version])
    if not proof['verified']:raise ValueError('Strict source response proof failed: '+proof['reason'])
    if not q.assess_article(probe,source_response_provenance=proof)['text_complete']:raise ValueError('Full-text quality checks fail')
    return doc,date_added

def prepare(path,folder):
    check_source();path=Path(path)
    if sha(path)!=CANDIDATE_SHA:raise ValueError('Final candidate file changed')
    items=json.loads(path.read_text('utf-8'));ids=[x['article_id'] for x in items]
    with db.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        actual=conn.execute('SELECT * FROM articles WHERE id=ANY(%s)',(ids,)).fetchall()
        versions=conn.execute('SELECT article_id,version,content_hash,document FROM article_versions WHERE article_id=ANY(%s)',(ids,)).fetchall()
    byid={r['id']:r for r in actual};vmap={(v['article_id'],v['version']):v for v in versions};ready=[];skips=[];reviews=[]
    for item in items:
        current=byid.get(item['article_id'])
        if current and usable(current):
            skips.append({'article_id':current['id'],'current_version':current['version'],'reason':'ALREADY_COMPLETE_NO_WRITE'});continue
        try:
            if not current:raise ValueError('Current article missing')
            version=vmap[(item['article_id'],item['baseline_version'])]
            doc,date_added=prepare_document(item,current,version)
            ready.append({'article_id':current['id'],'expected_version':current['version'],'expected_content_hash':current['content_hash'],
                'prior_version_fingerprint':q.digest(version),'document':doc,'publication_date_added':date_added})
        except Exception as error:reviews.append({'article_id':item['article_id'],'reason':sanitize(str(error))})
    out=Path(folder)/('offline-batch-prepared-'+datetime.now(q.BJ).strftime('%Y%m%d-%H%M%S%f')+'.json')
    report={'prepared_at':datetime.now(q.BJ).isoformat(),'parser_sha256':PARSER_SHA,'quality_sha256':QUALITY_SHA,
        'candidate_sha256':CANDIDATE_SHA,'candidates':len(items),'ready':ready,'skipped':skips,'review_required':reviews,
        'network_requests':0,'database_rows_modified':0}
    dump(out,report)
    return {'path':str(out),'candidates':len(items),'ready':len(ready),'skipped':len(skips),'review_required':reviews,
        'new_dom_dates':sum(bool(x['publication_date_added']) for x in ready),'production_rows_modified':0}

@contextmanager
def use_connection(conn):
    original=db.connection
    @contextmanager
    def same_connection():yield conn
    db.connection=same_connection
    try:yield
    finally:db.connection=original

def run_one(entry,job_id):
    document=entry['document'];aid=entry['article_id']
    body_key='body:'+document['content_hash']+'|'+document['source_kind']+'|'+document['title']
    identity=hashlib.sha256(document['url'].encode()).hexdigest()
    with db.connection() as conn:
        # Match the normal writer's advisory-lock ordering and keep all normal
        # save/extract calls in this transaction. Per-document commits provide
        # durable checkpoints and protect newer/better source versions.
        conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(body_key,))
        conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(identity,))
        current=conn.execute('SELECT * FROM articles WHERE id=%s FOR UPDATE',(aid,)).fetchone()
        job=conn.execute('SELECT * FROM jobs WHERE id=%s FOR UPDATE',(job_id,)).fetchone()
        if job['status']=='completed':return {'job_id':job_id,'article_id':aid,'operation':'PRIOR_COMPLETED_JOB_REUSED'}
        if usable(current):
            receipt={'article_id':aid,'operation':'CURRENT_COMPLETE_BODY_REUSED','current_version':current['version'],'network_requests':0,'request_sent':False}
            conn.execute("UPDATE jobs SET status='completed',business_state='COMPLETED',paused=false,result=%s,error='',updated_at=now() WHERE id=%s",(db.Jsonb({'offline_reparse_receipt':receipt}),job_id))
            return dict(receipt,job_id=job_id)
        if current['version']!=entry['expected_version'] or current['content_hash']!=entry['expected_content_hash']:
            conn.execute("UPDATE jobs SET status='blocked',business_state='BLOCKED',paused=true,error='Source version changed; manual review required',updated_at=now() WHERE id=%s",(job_id,))
            return {'job_id':job_id,'article_id':aid,'operation':'CHANGED_SOURCE_REVIEW_NO_WRITE'}
        old=conn.execute('SELECT article_id,version,content_hash,document FROM article_versions WHERE article_id=%s AND version=%s',(aid,entry['expected_version'])).fetchone()
        if q.digest(old)!=entry['prior_version_fingerprint']:raise ValueError('Prior immutable version fingerprint changed')
        job=conn.execute("UPDATE jobs SET status='running',business_state='RUNNING',paused=false,attempts=attempts+1,worker_token=%s,lease_until=now()+interval '10 minutes',updated_at=now() WHERE id=%s RETURNING *",(worker.WORKER_TOKEN,job_id)).fetchone()
        token=CURRENT_JOB.set(job_id)
        try:
            with use_connection(conn):
                result=worker.save_and_extract(document,job)
                actual=db.one('SELECT * FROM articles WHERE id=%s',(result['article_id'],))
                previous=db.one('SELECT article_id,version,content_hash,document FROM article_versions WHERE article_id=%s AND version=%s',(aid,entry['expected_version']))
                observations=db.rows('SELECT * FROM article_acquisition_observations WHERE job_id=%s',(job_id,))
                if q.digest(previous)!=entry['prior_version_fingerprint']:raise ValueError('Earlier immutable version changed')
                if not usable(actual):raise ValueError('Saved actual text is not complete')
                if len(observations)!=1 or observations[0]['actual_request_sent'] is not False or observations[0]['http_status'] is not None:
                    raise ValueError('Offline observation falsely represents a current request')
                if actual['id']==aid:
                    if actual['version']!=entry['expected_version']+1 or actual['url']!=current['url']:raise ValueError('Same-URL version append failed')
                    for field in ('source_kind','title'):
                        if actual[field]!=current[field]:raise ValueError('Original indexed source/title changed')
                    if actual['document']['metadata'].get('permission_state')!=current['document']['metadata'].get('permission_state'):
                        raise ValueError('Original permission changed')
                    operation='SAME_URL_VERSION_APPENDED'
                else:
                    alias=db.one('SELECT * FROM article_aliases WHERE url=%s AND article_id=%s',(current['url'],actual['id']))
                    if not alias or actual['content_hash']!=document['content_hash']:raise ValueError('Unproven duplicate body reuse')
                    operation='DUPLICATE_BODY_REUSED'
                receipt={'operation':operation,'operation_execution_status':'COMPLETED','article_id':aid,
                    'actual_complete_article_id':actual['id'],'url':current['url'],'old_version':entry['expected_version'],
                    'new_version':actual['version'],'new_content_hash':actual['content_hash'],'text_chars':len(actual['document'].get('markdown','')),
                    'old_version_unchanged':True,'network_requests':0,'request_sent':False,'current_http_status':None,
                    'original_http_evidence':document['metadata']['original_http_evidence'],'publication_date_added':entry.get('publication_date_added'),
                    'parser_source_sha256':PARSER_SHA,'template_status':result.get('template_status'),'facts_independently_verified':False,
                    'acquisition_observation_id':observations[0]['id']}
                final={**result,'offline_reparse_receipt':receipt,'completed_scope':'one_stored_public_response_reparse_and_normal_save_extract'}
                db.one("UPDATE jobs SET status='completed',business_state='COMPLETED',result=%s,error='',lease_until=NULL,updated_at=now() WHERE id=%s RETURNING id",(db.Jsonb(final),job_id))
                db.log('存量公开HTML离线解析完成',job_id=job_id,details=receipt)
                if db.one('SELECT network_attempts FROM jobs WHERE id=%s',(job_id,))['network_attempts']!=0:
                    raise ValueError('Offline job recorded network attempts')
                return dict(receipt,job_id=job_id)
        finally:CURRENT_JOB.reset(token)

def execute(path,folder):
    check_source();prepared=json.loads(Path(path).read_text('utf-8'))
    if prepared['candidate_sha256']!=CANDIDATE_SHA or prepared['quality_sha256']!=QUALITY_SHA:raise ValueError('Prepared source hash mismatch')
    jobs=[]
    with db.connection() as conn:
        for entry in prepared['ready']:
            payload={'document':entry['document'],'channel_id':'local_processing','operation_scope':'verified_archived_public_html_reparse',
                     'expected_article_id':entry['article_id'],'expected_version':entry['expected_version'],'expected_hash':entry['expected_content_hash']}
            key='offline-final:'+PARSER_SHA+':'+entry['article_id']+':'+str(entry['expected_version'])
            job=conn.execute("INSERT INTO jobs(id,kind,payload,dedupe_key,paused,channel_id,max_attempts) VALUES(%s,'document',%s,%s,true,'local_processing',1) ON CONFLICT(dedupe_key) DO UPDATE SET dedupe_key=EXCLUDED.dedupe_key RETURNING id",(db.uid(),db.Jsonb(payload),key)).fetchone()
            jobs.append((entry,job['id']))
    stamp=datetime.now(q.BJ).strftime('%Y%m%d-%H%M%S%f');checkpoint=Path(folder)/('offline-batch-execution-'+stamp+'.jsonl');results=[]
    with checkpoint.open('x',encoding='utf-8') as stream:
        for index,(entry,job_id) in enumerate(jobs,1):
            check_source()
            try:receipt=run_one(entry,job_id)
            except Exception as error:
                with db.connection() as conn:
                    conn.execute("UPDATE jobs SET status='failed',business_state='FAILED',paused=true,error=%s,lease_until=NULL,updated_at=now() WHERE id=%s",(sanitize(str(error))[:1600],job_id))
                receipt={'job_id':job_id,'article_id':entry['article_id'],'operation':'FAILED_NO_AUTOMATIC_RETRY','error':sanitize(str(error)),'network_requests':0}
            results.append(receipt);stream.write(json.dumps(receipt,ensure_ascii=False,default=str)+'\n');stream.flush()
            if index==1 or index%10==0:print(json.dumps({'completed_candidates':index,'total':len(jobs),'operations':dict(Counter(x['operation'] for x in results))},ensure_ascii=False),flush=True)
    report={'observed_at':datetime.now(q.BJ).isoformat(),'prepared_path':str(Path(path).resolve()),'checkpoint_path':str(checkpoint.resolve()),
            'candidate_count':prepared['candidates'],'previous_complete_skipped':prepared['skipped'],'preflight_review':prepared['review_required'],
            'operations':dict(Counter(x['operation'] for x in results)),'results':results,'network_requests':0,'parser_source_sha256':PARSER_SHA,
            'quality_policy':q.VERSION,'collection_policy':q.METRICS_VERSION}
    output=Path(folder)/('offline-batch-execution-'+stamp+'.json');dump(output,report)
    return {'path':str(output),'checkpoint':str(checkpoint),'operations':report['operations'],'previous_complete_skipped':len(prepared['skipped']),'network_requests':0}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('mode',choices=['prepare','execute']);p.add_argument('--input',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    print(json.dumps(prepare(a.input,a.output) if a.mode=='prepare' else execute(a.input,a.output),ensure_ascii=False))

