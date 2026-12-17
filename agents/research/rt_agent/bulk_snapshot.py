"""Pinned official metadata ZIP bootstrap; bounded resumable public downloads.

No Kaggle account, application token, model, full text or research code is used.
The standard-library HTTP/TLS and zipfile implementations handle the transfer
and archive. Existing public-IP validation and shared provider locks are reused.
"""
from __future__ import annotations
import hashlib,http.client,json,os,re,socket,ssl,time,zipfile
from contextlib import contextmanager
from pathlib import Path
from .storage_paths import stored_path, bulk_root
from urllib.parse import urljoin,urlsplit,urlunsplit
from psycopg.types.json import Jsonb
from . import acquisition,history,monitor_store as ms,store

MAX_ARCHIVE_BYTES=2_500_000_000
DIRECTORY=bulk_root()
DEFAULT_CHUNK=128*1024*1024

def manifest():
    return json.loads((store.ROOT/'config/arxiv_snapshot_manifest_310.json').read_text('utf-8-sig'))

def validate_manifest(value):
    if value.get('dataset')!='Cornell-University/arxiv' or value.get('dataset_version')!=310:
        raise acquisition.AcquisitionError('Only the explicitly approved official snapshot version is enabled',code='bulk_manifest_invalid')
    expected='https://www.kaggle.com/api/v1/datasets/download/Cornell-University/arxiv?datasetVersionNumber=310'
    if value.get('download_url')!=expected or value.get('member_name')!='arxiv-metadata-oai-snapshot.json':
        raise acquisition.AcquisitionError('Snapshot URL/member differs from the approved official manifest',code='bulk_manifest_invalid')
    if not 0<int(value.get('expected_archive_bytes',0))<=MAX_ARCHIVE_BYTES:
        raise acquisition.AcquisitionError('Archive exceeds the approved metadata byte budget',code='bulk_byte_budget')
    if not re.fullmatch(r'[a-f0-9]{32}',value.get('expected_archive_md5','')):
        raise acquisition.AcquisitionError('The public source object MD5 is missing',code='bulk_manifest_invalid')
    return value

def paths(asset):
    base=DIRECTORY.resolve()
    archive=stored_path(asset['archive_path']).resolve();partial=stored_path(asset['partial_path']).resolve()
    if archive==base or partial==base or not archive.is_relative_to(base) or not partial.is_relative_to(base):
        raise acquisition.AcquisitionError('Snapshot paths must stay in the approved new bulk directory',code='bulk_unsafe_path')
    return archive,partial

@contextmanager
def _range_response(value,start,end):
    url=value['download_url']
    for _ in range(6):
        parts,address=acquisition.public_target(url)
        if parts.scheme!='https' or parts.hostname not in ('www.kaggle.com','storage.googleapis.com'):
            raise acquisition.AcquisitionError('Unexpected bulk distribution redirect host',code='bulk_untrusted_redirect')
        provider,interval=acquisition._provider(url)
        with acquisition._provider_lock(provider) as state_path:
            state=json.loads(state_path.read_text('utf-8')) if state_path.exists() else {}
            delay=float(state.get('next_at',0))-time.time()
            if delay>10:raise acquisition.AcquisitionError('Bulk provider cooldown',code='rate_limited',retry_after=int(delay)+1)
            if delay>0:time.sleep(delay)
            port=parts.port or 443
            conn=http.client.HTTPSConnection(parts.hostname,port,timeout=60,context=ssl.create_default_context())
            conn._create_connection=lambda _addr,timeout=60,source_address=None:socket.create_connection((address,port),timeout,source_address)
            try:
                # No Authorization/cookie/environment-derived headers are read.
                conn.request('GET',urlunsplit(('','',parts.path or '/',parts.query,'')),headers={
                    'User-Agent':'ResearchTechnologyAgent/0.1 (official public metadata bootstrap)',
                    'Accept-Encoding':'identity','Range':f'bytes={start}-{end}'})
                response=conn.getresponse();headers={k.lower():v for k,v in response.getheaders()}
                if response.status in (301,302,303,307,308):
                    if not headers.get('location'):raise acquisition.AcquisitionError('Bulk redirect omitted Location',code='bulk_redirect_invalid')
                    url=urljoin(url,headers['location']);continue
                if response.status in (403,429,503):
                    wait=max(60,acquisition._retry_delay(headers.get('retry-after','0')))
                    state_path.write_text(json.dumps({'next_at':time.time()+wait}),encoding='utf-8')
                    raise acquisition.AcquisitionError('Public bulk distribution denied or rate limited the request',code='bulk_access_restricted',retry_after=wait)
                yield response,headers
                return
            finally:
                conn.close()
                # Preserve an upstream cooldown written above.
                previous=json.loads(state_path.read_text('utf-8')) if state_path.exists() else {}
                state_path.write_text(json.dumps({'next_at':max(float(previous.get('next_at',0)),time.time()+interval)}),encoding='utf-8')
    raise acquisition.AcquisitionError('Bulk redirect chain exceeded its bound',code='bulk_redirect_invalid')

def validate_headers(status,headers,value,start,end):
    expected=int(value['expected_archive_bytes']);etag=headers.get('etag','').strip('"')
    if etag!=value['expected_archive_etag']:
        raise acquisition.AcquisitionError('Bulk object ETag changed; preserve the old partial file',code='bulk_object_changed')
    if status==206:
        match=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)',headers.get('content-range',''))
        if not match or tuple(map(int,match.groups()))!=(start,end,expected):
            raise acquisition.AcquisitionError('Range response does not match the exact frozen object/range',code='bulk_range_invalid')
        if int(headers.get('content-length',0))!=end-start+1:
            raise acquisition.AcquisitionError('Bulk partial response length mismatch',code='bulk_range_invalid')
    elif status==200 and start==0 and int(headers.get('content-length',0))==expected:
        pass
    else:
        raise acquisition.AcquisitionError('Cannot append a response which ignored the requested resume range',code='bulk_resume_refused')
    if 'zip' not in headers.get('content-type','').lower():
        raise acquisition.AcquisitionError('Bulk response is not a ZIP metadata distribution',code='bulk_content_invalid')

def verify_archive(path,value):
    if path.stat().st_size!=int(value['expected_archive_bytes']):
        raise acquisition.AcquisitionError('Archive byte length does not match the frozen manifest',code='bulk_incomplete')
    sha=hashlib.sha256();md5=hashlib.md5(usedforsecurity=False)
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(8*1024*1024),b''):sha.update(chunk);md5.update(chunk)
    if md5.hexdigest()!=value['expected_archive_md5']:
        raise acquisition.AcquisitionError('Archive differs from the public source object MD5; retained for investigation',code='bulk_digest_mismatch')
    with zipfile.ZipFile(path) as archive:
        names=archive.namelist()
        if names!=[value['member_name']]:
            raise acquisition.AcquisitionError('Unexpected archive members; no extraction attempted',code='bulk_member_mismatch')
        info=archive.getinfo(value['member_name'])
        if info.file_size!=int(value['expected_member_bytes']) or info.flag_bits&1:
            raise acquisition.AcquisitionError('Member size/encryption differs from the metadata manifest',code='bulk_member_mismatch')
        bad=archive.testzip()  # Stream every byte; zipfile checks member CRC32.
        if bad:raise acquisition.AcquisitionError('ZIP member CRC verification failed',code='bulk_crc_mismatch')
    return {'archive_sha256':sha.hexdigest(),'archive_bytes':path.stat().st_size,
            'member_uncompressed_bytes':info.file_size,'member_crc32':info.CRC}

def process_download(task):
    asset=store.one('SELECT * FROM bulk_snapshot_assets WHERE id=%s',(task['payload']['snapshot_id'],))
    if not asset:raise ValueError('Registered snapshot manifest is missing')
    value=validate_manifest(asset['source_manifest']);archive,partial=paths(asset)
    if asset['state']=='verified':
        history.task_update(task,'completed',{'snapshot_id':asset['id'],'archive_sha256':asset['archive_sha256']});return
    DIRECTORY.mkdir(parents=True,exist_ok=True)
    if archive.exists():
        # A crash may expose the completed file before the DB integrity receipt.
        if partial.exists():raise acquisition.AcquisitionError('Both bulk paths exist; neither is overwritten',code='bulk_existing_path_conflict')
        source_path=archive
    else:
        source_path=partial
        if not partial.exists():
            if asset['downloaded_bytes']:
                raise acquisition.AcquisitionError('Previously recorded partial asset is missing',code='bulk_partial_missing')
            with partial.open('xb'):pass
        offset=partial.stat().st_size;expected=int(value['expected_archive_bytes'])
        if offset<asset['downloaded_bytes'] or offset>expected:
            raise acquisition.AcquisitionError('Partial asset size contradicts its durable checkpoint',code='bulk_partial_invalid')
        if offset<expected:
            end=min(expected-1,offset+DEFAULT_CHUNK-1)
            with _range_response(value,offset,end) as (response,headers):
                validate_headers(response.status,headers,value,offset,end)
                remaining=end-offset+1
                with partial.open('ab') as output:
                    while remaining:
                        chunk=response.read(min(8*1024*1024,remaining))
                        if not chunk:raise acquisition.AcquisitionError('Bulk response ended early; partial bytes retained',code='bulk_transfer_incomplete')
                        output.write(chunk);remaining-=len(chunk)
                    output.flush();os.fsync(output.fileno())
            downloaded=partial.stat().st_size
            store.one("UPDATE bulk_snapshot_assets SET state='downloading',downloaded_bytes=%s,download_etag=%s,error=NULL,updated_at=now() WHERE id=%s RETURNING id",(downloaded,value['expected_archive_etag'],asset['id']))
            if downloaded<expected:
                history.task_update(task,'queued',{'downloaded_bytes':downloaded,'expected_archive_bytes':expected})
                history.event(task['id'],'historical','bulk_snapshot_chunk','queued',{'snapshot_id':asset['id'],'downloaded_bytes':downloaded,'expected_archive_bytes':expected})
                return
    integrity=verify_archive(source_path,value)
    if source_path==partial:
        # Both resolved absolute paths were validated against the explicit D root.
        # This moves only this new completed public metadata file; no replacement.
        if archive.exists():raise acquisition.AcquisitionError('Completed asset destination already exists',code='bulk_existing_path_conflict')
        partial.rename(archive)
    with store.connection() as conn:
        conn.execute("""UPDATE bulk_snapshot_assets SET state='verified',archive_sha256=%s,archive_bytes=%s,
          member_uncompressed_bytes=%s,member_crc32=%s,downloaded_bytes=%s,verified_at=now(),updated_at=now(),error=NULL WHERE id=%s""",
          (integrity['archive_sha256'],integrity['archive_bytes'],integrity['member_uncompressed_bytes'],integrity['member_crc32'],integrity['archive_bytes'],asset['id']))
        scan=history.enqueue(conn,'historical','bulk_snapshot_scan','bulk-snapshot-scan:'+asset['id'],
          {'snapshot_id':asset['id'],'categories':value['target_categories'],'start_date':value['target_start'],'end_date':value['target_end'],
           'priority':'bulk_bootstrap'})
    history.task_update(task,'completed',dict(integrity,snapshot_id=asset['id'],scan_task_id=scan))
    history.event(task['id'],'historical','bulk_snapshot_integrity_verified','completed',dict(integrity,snapshot_id=asset['id'],scan_task_id=scan,fulltext_downloaded=False))

def process(task):
    if task['kind']=='bulk_snapshot_download':return process_download(task)
    if task['kind']=='bulk_snapshot_scan':
        from .bulk_snapshot_scan import process as scan_process
        return scan_process(task)
    raise ValueError('Unknown bulk snapshot stage')

def seed():
    value=validate_manifest(manifest());sid='cornell-arxiv-v310';base=DIRECTORY.resolve()
    archive=base/(sid+'.zip');partial=base/(sid+'.zip.part')
    with store.connection() as conn:
        prior=conn.execute('SELECT * FROM bulk_snapshot_assets WHERE id=%s',(sid,)).fetchone()
        if prior is None and (archive.exists() or partial.exists()):
            raise acquisition.AcquisitionError('An untracked file occupies the new snapshot path; preserved',code='bulk_existing_untracked_file')
        conn.execute("""INSERT INTO bulk_snapshot_assets(id,source_manifest,archive_path,partial_path,member_name)
          VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",(sid,Jsonb(value),str(archive),str(partial),value['member_name']))
        tid=history.enqueue(conn,'historical','bulk_snapshot_download','bulk-snapshot-download:'+sid,{'snapshot_id':sid,'priority':'bulk_bootstrap'})
    return {'snapshot_id':sid,'download_task_id':tid,'expected_archive_bytes':value['expected_archive_bytes'],'archive_path':str(archive)}
