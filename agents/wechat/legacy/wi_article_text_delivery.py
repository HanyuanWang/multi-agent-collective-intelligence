"""Export actual permitted body text bound to an immutable acquisition snapshot.

Read-only against PostgreSQL. No fetching, extraction, identity claims or raw
record updates. Metadata permission is a local storage declaration, not a
publisher redistribution licence.
"""
from __future__ import annotations
import argparse,csv,hashlib,json,sys,zipfile
from datetime import datetime
from pathlib import Path
sys.path[:0]=[str(Path(__file__).resolve().parent.parent/'.local-deps'),str(Path(__file__).resolve().parent)]
import wi_article_quality as quality
import wi_db as db


def resolve_text_record(discovery,versions):
    candidates=[row for row in discovery['documents'] if row['quality']['text_complete'] and row.get('article_id')]
    if not candidates:return None,'NO_COMPLETE_LIBRARY_DOCUMENT'
    observed=min(candidates,key=lambda row:row['quality']['quality_level'])
    review=observed.get('eligibility') or {}
    version=versions.get((observed['article_id'],review.get('article_version')))
    if not version or quality.digest(version['document'])!=review.get('document_hash'):
        return None,'EXACT_SNAPSHOT_VERSION_OR_DOCUMENT_HASH_UNAVAILABLE'
    document=version['document']
    assessed=quality.assess_article(document)
    if not assessed['text_complete'] or assessed['permission_state'] in ('UNKNOWN','METADATA_ONLY','ACCESS_RESTRICTED'):
        return None,'LOCAL_FULL_TEXT_STORAGE_PERMISSION_NOT_ESTABLISHED'
    text=document.get('markdown') or '\n\n'.join(p.get('text','') for p in document.get('paragraphs',[]))
    if not text.strip():return None,'STORED_TEXT_EMPTY'
    metadata=document.get('metadata',{}) or {};historical=metadata.get('original_http_evidence') or {};offline=metadata.get('offline_reparse') or {}
    is_offline=document.get('acquisition_method')=='public_snapshot_reparse' and metadata.get('request_sent') is False and metadata.get('network_requests')==0
    origin='OFFLINE_EXISTING_PUBLIC_ARCHIVE' if is_offline else 'OBSERVED_PUBLIC_OR_AUTHORIZED_RESPONSE' if metadata.get('http_status')==200 or metadata.get('authenticated_read') else 'LOCAL_ARCHIVE_OR_UNDETERMINED'
    return {'key':discovery['key'],'body_origin':origin,
        'current_request_sent':metadata.get('request_sent'),'network_requests_in_this_operation':metadata.get('network_requests'),
        'historical_http_status':historical.get('http_status'),'historical_response_observed_at':historical.get('response_observed_at'),
        'historical_response_sha256':historical.get('response_sha256'),'historical_source_version':offline.get('source_version'),
        'article_id':observed['article_id'],'article_version':version['version'],
        'document_hash':review['document_hash'],'stored_content_hash':version['content_hash'],
        'title':document.get('title') or observed['title'],'source_url':observed['url'],
        'source_kind':document.get('source_kind') or observed['source_kind'],
        'original_wechat_url':assessed['original_wechat_url'],
        'quality_level':assessed['quality_level'],'content_relation':assessed['content_relation'],
        'permission_state':assessed['permission_state'],
        'content_storage_allowed':document.get('metadata',{}).get('content_storage_allowed'),
        'permission_basis':'saved_local_storage_declaration; not_a_publisher_redistribution_licence',
        'publisher_redistribution_licence':'NOT_ESTABLISHED_BY_THIS_EXPORT',
        'acquisition_method':assessed['evidence']['acquisition_method'],
        'http_status':assessed['evidence']['http_status'],'media_complete':assessed['media_complete'],
        'text_chars':len(text),'text_sha256':hashlib.sha256(text.encode('utf-8')).hexdigest(),'text':text},None


def export_text_bundle(proof_path,output_dir):
    proof_path=Path(proof_path).resolve();proof=json.loads(proof_path.read_text('utf-8'))
    discoveries=proof['new_complete_text_records']
    ids=sorted({d['article_id'] for row in discoveries for d in row['documents'] if d.get('article_id')})
    with db.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        rows=conn.execute('SELECT article_id,version,content_hash,document FROM article_versions WHERE article_id=ANY(%s)',(ids,)).fetchall()
    versions={(r['article_id'],r['version']):r for r in rows}
    root=Path(output_dir).resolve()/('complete-text-'+datetime.now(quality.BJ).strftime('%Y%m%d-%H%M%S%f'))
    root.mkdir(parents=True,exist_ok=False);(root/'texts').mkdir()
    index=[];withheld=[]
    with (root/'articles.jsonl').open('w',encoding='utf-8',newline='\n') as stream:
        for discovery in discoveries:
            record,reason=resolve_text_record(discovery,versions)
            if record is None:
                withheld.append({'key':discovery['key'],'reason':reason,'text_exported':False});continue
            filename='texts/'+record['article_id']+'-v'+str(record['article_version'])+'.txt'
            target=root/filename;target.write_text(record['text'],encoding='utf-8',newline='\n')
            if hashlib.sha256(target.read_bytes()).hexdigest()!=record['text_sha256']:raise RuntimeError('Export text hash mismatch')
            record['text_path']=filename
            stream.write(json.dumps(record,ensure_ascii=False)+'\n')
            index.append({k:v for k,v in record.items() if k!='text'})
    (root/'index.json').write_text(json.dumps(index,ensure_ascii=False,indent=2),'utf-8')
    if index:
        with (root/'index.csv').open('w',encoding='utf-8-sig',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=list(index[0]));writer.writeheader();writer.writerows(index)
    manifest={'snapshot':proof['snapshot'],'proof_path':str(proof_path),
        'proof_sha256':hashlib.sha256(proof_path.read_bytes()).hexdigest(),
        'requested_complete_article_keys':len(discoveries),'actual_text_files_exported':len(index),
        'withheld_metadata_only':withheld,'text_chars_exported':sum(row['text_chars'] for row in index),
        'quality_policy':quality.VERSION,'collection_policy':proof.get('policy_version'),
        'raw_database_rows_modified':0,'network_requests':0,
        'body_origin_counts':dict(__import__('collections').Counter(row['body_origin'] for row in index)),
        'permission_note':'仅导出既有本地保存声明允许且文字完整的实际内容；未建立发布者再分发许可。权限不明或版本证据不足只保留元数据。',
        'media_note':'文字完整与媒体完整分别记录；官网独立正文及公开报道不作微信公众号原文或已确认转载。',
        'files':{'text_folder':'texts','metadata_json':'index.json','metadata_csv':'index.csv','actual_full_text_jsonl':'articles.jsonl'}}
    (root/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),'utf-8')
    archive=root.with_suffix('.zip')
    with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED) as zipped:
        for path in sorted(root.rglob('*')):
            if path.is_file():zipped.write(path,path.relative_to(root))
    return {'path':str(root),'zip':str(archive),'manifest':str(root/'manifest.json'),
        'actual_text_files_exported':len(index),'withheld_metadata_only':len(withheld),
        'text_chars_exported':manifest['text_chars_exported'],'snapshot':manifest['snapshot'],
        'network_requests':0,'raw_database_rows_modified':0}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--proof',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    print(json.dumps(export_text_bundle(args.proof,args.output),ensure_ascii=False))
