"""Controlled same-URL decoding repair from an already stored public response.

No source requests. Creates a durable local document job and calls the normal
worker save/extract chain, retaining earlier immutable article versions.
"""
from __future__ import annotations
import argparse,copy,hashlib,json,sys
from datetime import datetime,timezone
from pathlib import Path
sys.path[:0]=[str(Path(__file__).resolve().parent.parent/'.local-deps'),str(Path(__file__).resolve().parent)]
from bs4 import UnicodeDammit
import wi_db as db
import wi_article_quality as quality
import wi_worker as worker
from wi_acquisition import parse_document,PUBLIC_RESPONSE_ROOT

VERSION='public-snapshot-decoding-reparse-1.0'


def prepare_reparse(row):
    original=row['document'];metadata=original.get('metadata',{})
    if row['analysis_allowed'] or row['integrity_status']!='PARTIAL_CONTENT':raise ValueError('Only an existing incomplete partial body may use this decoding repair')
    if metadata.get('http_status')!=200 or metadata.get('content_storage_allowed') is not True:
        raise ValueError('An actual prior public HTTP 200 and local content-storage declaration are required')
    path=Path(metadata.get('public_response_path','')).resolve()
    if not path.is_relative_to(PUBLIC_RESPONSE_ROOT.resolve()) or not path.is_file():raise ValueError('Public response archive missing or outside permitted archive root')
    data=path.read_bytes();response_hash=hashlib.sha256(data).hexdigest()
    if response_hash!=metadata.get('response_sha256'):raise ValueError('Stored HTTP body hash mismatch')
    decoded=UnicodeDammit(data,is_html=True)
    if not decoded.unicode_markup or '\ufffd' in decoded.unicode_markup:raise ValueError('Byte decoding has unverified replacement characters')
    parsed=parse_document(decoded.unicode_markup,row['url'],source_kind=row['source_kind'])
    decoded_title=parsed.get('title');decoded_date=parsed.get('published_at')
    # Preserve the prior indexed source/title/date/permission, even when the
    # old title itself had damaged encoding. Correct page text is separately
    # recorded as decoding evidence rather than an unreviewed identity edit.
    for key in ('title','published_at','source_kind','publisher'):
        parsed[key]=row.get(key)
    parsed['author']=original.get('author','')
    parsed['url']=row['url'];parsed['original_url']=original.get('original_url','')
    parsed['acquisition_method']='public_snapshot_reparse';parsed['allow_model']=False
    parsed['metadata']={**copy.deepcopy(metadata),'http_status':None,
        'content_type':'application/x-local-public-html-reparse','provider':'public_snapshot_reparse',
        'request_sent':False,'network_requests':0,'offline_snapshot_reparse':True,
        'observed_at':datetime.now(timezone.utc).isoformat(),
        'raw_evidence_path':str(path),'decoded_page_title':decoded_title,'decoded_page_published_at':decoded_date,
        'snapshot_reparse_policy':VERSION,'snapshot_reparse_original_article_version':row['version'],
        'original_http_evidence':{'http_status':metadata['http_status'],'content_type':metadata.get('content_type'),
            'response_sha256':response_hash,'response_observed_at':original.get('collected_at'),
            'response_archive_path':str(path),'scope':'historical_response_not_a_new_request'},
        'byte_decoding':{'encoding':decoded.original_encoding,'replacement_characters':0,
            'utf8_fallback_replacement_characters':data.decode('utf-8','replace').count('\ufffd')}}
    assessed=quality.assess_article(parsed)
    if not assessed['text_complete'] or parsed['integrity_status'] not in quality.COMPLETE:
        raise ValueError('Existing full-body checks still fail; no complete version will be saved')
    return parsed


def run_reparse(article_id,expected_version,output_dir):
    row=db.one('SELECT * FROM articles WHERE id=%s',(article_id,))
    if not row or row['version']!=expected_version:raise ValueError('Expected current immutable article version no longer matches')
    old_version=db.one('SELECT * FROM article_versions WHERE article_id=%s AND version=%s',(article_id,expected_version))
    if not old_version or old_version['content_hash']!=row['content_hash']:raise ValueError('Original immutable version cannot be confirmed')
    old_fingerprint=quality.digest(old_version);document=prepare_reparse(row)
    key='offline-public-decoding:'+article_id+':'+document['metadata']['response_sha256']+':'+VERSION
    payload={'document':document,'channel_id':'local_processing','offline_reparse_article_id':article_id,
             'offline_reparse_expected_version':expected_version,'operation_scope':'decode_existing_public_html_and_append_same_url_version'}
    with db.connection() as conn:
        job=conn.execute('''INSERT INTO jobs(id,kind,payload,dedupe_key,paused,channel_id,max_attempts)
            VALUES(%s,'document',%s,%s,true,'local_processing',1)
            ON CONFLICT(dedupe_key) DO UPDATE SET dedupe_key=EXCLUDED.dedupe_key RETURNING *''',
            (db.uid(),db.Jsonb(payload),key)).fetchone()
        if job['status']!='queued' or not job['paused']:raise ValueError('Existing controlled job must be inspected; never rerun blindly')
        job=conn.execute('''UPDATE jobs SET status='running',business_state='RUNNING',paused=false,
            attempts=attempts+1,worker_token=%s,lease_until=now()+interval '5 minutes',updated_at=now()
            WHERE id=%s AND status='queued' AND paused RETURNING *''',(worker.WORKER_TOKEN,job['id'])).fetchone()
        if not job:raise RuntimeError('Could not claim controlled local job')
    db.log('开始执行已有公开HTML离线编码重解析',job_id=job['id'],details={'network_requests':0,'article_id':article_id,'old_version':expected_version})
    try:
        result=worker.save_and_extract(document,job)
        after=db.one('SELECT * FROM articles WHERE id=%s',(article_id,))
        old_after=db.one('SELECT * FROM article_versions WHERE article_id=%s AND version=%s',(article_id,expected_version))
        observations=db.rows('SELECT * FROM article_acquisition_observations WHERE job_id=%s',(job['id'],))
        if quality.digest(old_after)!=old_fingerprint:raise RuntimeError('Prior immutable version changed')
        if after['url']!=row['url'] or after['version']!=expected_version+1:raise RuntimeError('Same article/version append check failed')
        for field in ('title','published_at','source_kind'):
            if after[field]!=row[field]:raise RuntimeError('Indexed source/title/date unexpectedly changed')
        if not quality.assess_article(after)['text_complete']:raise RuntimeError('Saved actual text is not usable')
        if len(observations)!=1 or observations[0]['actual_request_sent'] is not False or observations[0]['http_status'] is not None:
            raise RuntimeError('Offline acquisition observation incorrectly reports a new HTTP request')
        receipt={'operation_scope':payload['operation_scope'],'operation_execution_status':'COMPLETED',
            'article_id':article_id,'url':row['url'],'old_version':expected_version,'new_version':after['version'],
            'prior_version_unchanged':True,'old_content_hash':row['content_hash'],'new_content_hash':after['content_hash'],
            'old_status':row['integrity_status'],'new_status':after['integrity_status'],
            'text_chars':len(after['document'].get('markdown','')),'network_requests':0,'request_sent':False,
            'current_http_status':None,'historical_http_evidence':document['metadata']['original_http_evidence'],
            'decoding':document['metadata']['byte_decoding'],'decoded_page_title':document['metadata']['decoded_page_title'],
            'indexed_title_date_source_and_permission_preserved':True,
            'extraction_template_status':result.get('template_status'),'facts_independently_verified':False,
            'acquisition_observation_id':observations[0]['id']}
        final={**result,'offline_reparse_receipt':receipt,'completed_scope':'single_existing_article_offline_decoding_repair'}
        stored=db.one('''UPDATE jobs SET status='completed',business_state='COMPLETED',result=%s,error='',
            lease_until=NULL,updated_at=now() WHERE id=%s AND worker_token=%s RETURNING *''',
            (db.Jsonb(final),job['id'],worker.WORKER_TOKEN))
        if not stored or stored['network_attempts']!=0:raise RuntimeError('Durable offline completion receipt check failed')
        db.log('已有公开HTML离线编码重解析完成',job_id=job['id'],details=receipt)
        folder=Path(output_dir).resolve();folder.mkdir(parents=True,exist_ok=True)
        path=folder/('offline-decoding-recovery-'+datetime.now(quality.BJ).strftime('%Y%m%d-%H%M%S%f')+'.json')
        report={'job_id':job['id'],'job_status':stored['status'],'job_kind':stored['kind'],'channel_id':stored['channel_id'],
                'network_attempts':stored['network_attempts'],'receipt':receipt,'shared_runtime_modules_modified':False}
        path.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),'utf-8')
        return {**report,'path':str(path)}
    except Exception as error:
        db.one("UPDATE jobs SET status='failed',business_state='FAILED',error=%s,lease_until=NULL,updated_at=now() WHERE id=%s RETURNING id",
               (str(error)[:1600],job['id']))
        raise


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--article-id',required=True)
    parser.add_argument('--expected-version',type=int,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();print(json.dumps(run_reparse(args.article_id,args.expected_version,args.output),ensure_ascii=False,default=str))
