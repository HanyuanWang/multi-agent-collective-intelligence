"""Resumable ZIP/JSONL scan of a verified official arXiv metadata snapshot.

The standard-library ZIP reader streams the member without extracting 5.6 GB.
All-source identity audit and immutable compressed candidate batches stay beside
the approved archive on D:. PostgreSQL receives selected identities, lightweight
queue references and checkpoints. Snapshot coverage and a current OAI tail are
different claims; neither local row counts nor this scanner invent a denominator.
"""
from __future__ import annotations
import atexit,gzip,hashlib,json,os,re,sqlite3,tempfile,threading,zipfile
from contextlib import closing
from datetime import date,datetime,timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from .storage_paths import stored_path, bulk_root
from psycopg.types.json import Jsonb
from . import acquisition,history,paper_dedup,store

VERSION='official-arxiv-zip-jsonl-scan-1'
SOURCE='arxiv_official_kaggle_snapshot'
FORMAT='jsonl-gzip-v1'
BATCH_LINES=10000
MAX_LINE_BYTES=8_000_000
_READERS={}
_READERS_LOCK=threading.Lock()

def _sha(value):return hashlib.sha256(value).hexdigest()

def _source_url(manifest):
    version=int(manifest.get('dataset_version',manifest.get('version',310)))
    return f'https://www.kaggle.com/datasets/Cornell-University/arxiv/versions/{version}'

def _date(value):
    if not isinstance(value,str) or not value.strip():return None
    value=value.strip()
    try:
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):return date.fromisoformat(value).isoformat()
        parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
    except ValueError:
        try:parsed=parsedate_to_datetime(value)
        except (ValueError,TypeError,OverflowError):return None
    if parsed.tzinfo is None:return None
    return parsed.astimezone(timezone.utc).isoformat()

def _record_header(record):
    """Read only identity, category and v1 date before expensive normalization."""
    if not isinstance(record,dict):raise ValueError('Snapshot record is not a JSON object')
    identifier=paper_dedup.normalize_arxiv(record.get('id'))
    if not identifier:raise ValueError('Snapshot arXiv identity is missing or invalid')
    title=record.get('title')
    if not isinstance(title,str) or not title.strip():raise ValueError('Snapshot title is missing')
    raw_categories=record.get('categories')
    if not isinstance(raw_categories,str):raise ValueError('Snapshot categories must be source text')
    categories=list(dict.fromkeys(raw_categories.split()))
    first=None
    for version in record.get('versions',[]) if isinstance(record.get('versions'),list) else []:
        if isinstance(version,dict) and version.get('version')=='v1':
            first=_date(version.get('created'))
            if first:break
    return identifier,title,categories,first

def convert_record(record,asset,line_number,member_byte_offset,raw_record_sha256,raw_record_bytes):
    """Normalize one actual source record; never treat update_date as v1 date."""
    identifier,title,categories,original=_record_header(record)
    manifest=asset['source_manifest'];url=_source_url(manifest)
    locator={'type':'zip_jsonl','snapshot_asset_id':asset['id'],'archive_sha256':asset['archive_sha256'],
      'member':asset['member_name'],'line_number':line_number,'member_byte_offset':member_byte_offset,
      'raw_record_sha256':raw_record_sha256,'raw_record_bytes':raw_record_bytes}
    versions=[]
    for version in record.get('versions',[]) if isinstance(record.get('versions'),list) else []:
        if not isinstance(version,dict) or not re.fullmatch(r'v[1-9]\d*',str(version.get('version',''))):continue
        versions.append({'version':version['version'],'date':_date(version.get('created')),
           'raw_date':version.get('created'),'source_url':url,
           'locator':dict(locator,field='versions.created',version=version['version'])})
    versions.sort(key=lambda item:int(item['version'][1:]))
    latest=versions[-1] if versions else None
    label=latest['version'] if latest else None
    resolved=identifier+(label or '')
    authors=[]
    parsed=record.get('authors_parsed')
    if isinstance(parsed,list):
        for components in parsed:
            if not isinstance(components,(list,tuple)) or not 1<=len(components):continue
            keyname=str(components[0] or '').strip()
            forenames=str(components[1] or '').strip() if len(components)>1 else ''
            suffix=str(components[2] or '').strip() if len(components)>2 else ''
            name=' '.join(value for value in (forenames,keyname,suffix) if value)
            if name:authors.append({'name':name,'keyname':keyname,'forenames':forenames,'suffix':suffix or None,
                'source_components':list(components),'identity_status':'source_name_not_verified_identity'})
    meta={'arxiv_id':resolved,'canonical_arxiv_id':identifier,'arxiv_version':label,'version':label,
      'version_status':'explicit_snapshot_history' if label else 'not_provided_by_snapshot',
      'title':re.sub(r'\s+',' ',title).strip(),'original_title':title,'authors':authors,
      'authors_raw':record.get('authors'),'author_display':record.get('authors'),
      'authors_parsed_raw':parsed,'author_parsing_status':'source_structured_names' if authors else 'raw_text_requires_normalization',
      'affiliations':[],'institution_identity_status':'not_inferred_from_names',
      'abstract':record.get('abstract'),'first_submitted_at':original,
      'first_submission_status':'verified_snapshot_v1_history' if original else 'unknown_date',
      'latest_version_at':latest['date'] if latest else None,'version_at':latest['date'] if latest else None,
      'version_history':versions,'snapshot_source_update_date':record.get('update_date'),
      'categories':categories,'doi':record.get('doi'),'journal_reference':record.get('journal-ref'),
      'publication_status':'journal_reference_reported_unverified' if record.get('journal-ref') else 'preprint_unverified',
      'comments':record.get('comments'),'report_number':record.get('report-no'),'submitter':record.get('submitter'),
      'license':record.get('license'),'snapshot_metadata_license':manifest.get('license'),
      'metadata_source':SOURCE,'source_url':url,'source_version':'snapshot:'+str(manifest.get('dataset_version',310))+':sha256:'+asset['archive_sha256'],
      'snapshot_asset_id':asset['id'],'snapshot_id':asset['id'],'archive_sha256':asset['archive_sha256'],
      'snapshot_dataset':'Cornell-University/arxiv','snapshot_version':int(manifest.get('dataset_version',310)),
      'snapshot_member':asset['member_name'],'snapshot_line_number':line_number,
      'snapshot_metadata_updated_at':manifest.get('metadata_updated_at'),
      'metadata_locator':locator,'raw_record_sha256':raw_record_sha256,
      'last_synced_at':manifest.get('metadata_updated_at'),'snapshot_verified_at':str(asset['verified_at']),
      'pdf_url':'https://arxiv.org/pdf/'+resolved,'html_url':'https://arxiv.org/html/'+resolved,
      'links':[{'url':'https://arxiv.org/abs/'+resolved,'rel':'alternate'},
               {'url':'https://arxiv.org/pdf/'+resolved,'rel':'pdf'}, {'url':'https://arxiv.org/html/'+resolved,'rel':'html'}],
      'content_status':'metadata_only','fulltext_analyzed':False,
      'scope_class':'core' if set(categories)&set(history.CORE) else 'cross_discipline_candidate',
      'ai_relevance_status':'core_category_membership' if set(categories)&set(history.CORE) else 'undetermined_requires_topic_evidence',
      'copyright_boundary':'Snapshot metadata license does not relicense linked full text; no PDF downloaded or research code executed'}
    return {'candidate_key':'arxiv:'+identifier,'url':'https://arxiv.org/abs/'+resolved,'kind':'paper','title':meta['title'],'metadata':meta}

def _approved(path):
    root=bulk_root().resolve()
    path=stored_path(path).resolve()
    if not path.is_relative_to(root):raise acquisition.AcquisitionError('Snapshot asset is outside its approved storage root',code='snapshot_path_invalid')
    return path

def _verify_asset(asset):
    if asset.get('state')!='verified' or not asset.get('verified_at'):
        raise acquisition.AcquisitionError('Snapshot must pass archive/source verification before scanning',code='snapshot_not_verified')
    manifest=asset['source_manifest']
    if manifest.get('dataset')!='Cornell-University/arxiv':
        raise acquisition.AcquisitionError('Snapshot is not the officially linked Cornell distribution',code='snapshot_manifest_invalid')
    if not re.fullmatch(r'[0-9a-f]{64}',asset.get('archive_sha256') or ''):
        raise acquisition.AcquisitionError('Missing verified archive SHA-256',code='snapshot_not_verified')
    path=_approved(asset['archive_path'])
    stat=path.stat()
    if stat.st_size!=asset['archive_bytes'] or stat.st_size!=manifest['expected_archive_bytes']:
        raise acquisition.AcquisitionError('Verified archive size changed',code='snapshot_asset_changed')
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(4_194_304),b''):digest.update(block)
    if digest.hexdigest()!=asset['archive_sha256']:
        raise acquisition.AcquisitionError('Verified archive SHA-256 changed',code='snapshot_asset_changed')
    archive=zipfile.ZipFile(path,'r')
    try:
        info=archive.getinfo(asset['member_name'])
        if info.is_dir() or info.file_size!=asset['member_uncompressed_bytes'] or info.file_size!=manifest['expected_member_bytes'] or info.CRC!=asset['member_crc32']:
            raise acquisition.AcquisitionError('Snapshot member differs from its verified receipt',code='snapshot_member_changed')
    except Exception:
        archive.close();raise
    return path,stat,archive,info

class _Reader:
    def __init__(self,task_id,asset,offset,line_number):
        self.path,self.stat,self.archive,self.info=_verify_asset(asset)
        self.stream=self.archive.open(self.info,'r');self.stream.seek(offset)
        self.offset=offset;self.line_number=line_number;self.archive_sha256=asset['archive_sha256'];self.lock=threading.Lock()
        directory=_approved(self.path.parent/'scan-audit');directory.mkdir(exist_ok=True)
        self.audit_path=_approved(directory/(asset['id']+'.sqlite3'))
        self.audit=sqlite3.connect(self.audit_path,timeout=30,check_same_thread=False)
        self.audit.execute('PRAGMA journal_mode=WAL')
        self.audit.execute('CREATE TABLE IF NOT EXISTS scan_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
        self.audit.execute('CREATE TABLE IF NOT EXISTS source_ids(arxiv_id TEXT PRIMARY KEY,first_line INTEGER NOT NULL) WITHOUT ROWID')
        self.audit.execute('''CREATE TABLE IF NOT EXISTS matched_ids(arxiv_id TEXT PRIMARY KEY,first_line INTEGER NOT NULL,
            first_submitted_at TEXT,categories TEXT NOT NULL,date_status TEXT NOT NULL) WITHOUT ROWID''')
        stored=self.audit.execute("SELECT value FROM scan_meta WHERE key='archive_sha256'").fetchone()
        if stored and stored[0]!=asset['archive_sha256']:
            self.close();raise acquisition.AcquisitionError('Existing source identity audit belongs to another archive; preserved',code='snapshot_audit_conflict')
        self.audit.execute("INSERT OR IGNORE INTO scan_meta(key,value) VALUES('archive_sha256',?)",(asset['archive_sha256'],))
        self.audit.execute("INSERT OR IGNORE INTO scan_meta(key,value) VALUES('source_url',?)",(_source_url(asset['source_manifest']),))
        self.audit.commit()

    def check(self):
        current=self.path.stat()
        if current.st_size!=self.stat.st_size or current.st_mtime_ns!=self.stat.st_mtime_ns:
            raise acquisition.AcquisitionError('Snapshot archive changed during scan',code='snapshot_asset_changed')

    def close(self):
        for obj in (getattr(self,'stream',None),getattr(self,'archive',None),getattr(self,'audit',None)):
            if obj is not None:
                try:obj.close()
                except Exception:pass

def close_reader(task_id):
    with _READERS_LOCK:reader=_READERS.pop(task_id,None)
    if reader:reader.close()

def close_all():
    for key in tuple(_READERS):close_reader(key)
atexit.register(close_all)

def _reader(task_id,asset,offset,line):
    with _READERS_LOCK:
        value=_READERS.get(task_id)
        if value and (value.offset!=offset or value.line_number!=line or value.archive_sha256!=asset['archive_sha256']):
            value.close();value=None
        if value is None:value=_Reader(task_id,asset,offset,line);_READERS[task_id]=value
        return value

def _batch(reader,asset,scope,limit):
    selected=[];errors=[];identities=[];matched=[];stats={'categories':{},'months':{},'missing_v1_all_records':0}
    count=0;raw_bytes=0;last_hash=None
    while count<limit and reader.offset<reader.info.file_size:
        start=reader.offset;raw=reader.stream.readline(MAX_LINE_BYTES+1)
        if not raw:raise acquisition.AcquisitionError('ZIP member ended before verified size',code='snapshot_unexpected_eof')
        full_hash=hashlib.sha256(raw);length=len(raw);oversized=length>MAX_LINE_BYTES
        while oversized and not raw.endswith(b'\n') and reader.stream.tell()<reader.info.file_size:
            continuation=reader.stream.readline(MAX_LINE_BYTES+1);full_hash.update(continuation);length+=len(continuation)
            if not continuation or continuation.endswith(b'\n'):break
        reader.offset=reader.stream.tell();reader.line_number+=1;count+=1;raw_bytes+=length;last_hash=full_hash.hexdigest()
        locator={'snapshot_asset_id':asset['id'],'archive_sha256':asset['archive_sha256'],'member':asset['member_name'],
                 'line_number':reader.line_number,'member_byte_offset':start,'raw_record_bytes':length,'raw_record_sha256':last_hash}
        try:
            if oversized:raise ValueError('JSONL record exceeds bounded per-record parse size; complete source line remains in ZIP')
            record=json.loads(raw.decode('utf-8-sig' if start==0 else 'utf-8'))
            identifier,title,source_categories,first=_record_header(record)
            identities.append((identifier,reader.line_number))
            if not first:stats['missing_v1_all_records']+=1
            categories=set(source_categories)&set(scope['categories'])
            if not categories:continue
            if first and not scope['start_date']<=first[:10]<=scope['end_date']:continue
            candidate=convert_record(record,asset,reader.line_number,start,last_hash,length)
            selected.append(candidate)
            matched.append((identifier,reader.line_number,first,json.dumps(candidate['metadata']['categories']),candidate['metadata']['first_submission_status']))
            month=first[:7] if first else 'unknown'
            stats['months'][month]=stats['months'].get(month,0)+1
            for category in categories:stats['categories'][category]=stats['categories'].get(category,0)+1
        except (ValueError,TypeError,KeyError,UnicodeDecodeError) as exc:
            errors.append({'code':'snapshot_record_unparsed','message':str(exc)[:500],'locator':locator,
                           'raw_excerpt':raw[:2000].decode('utf-8',errors='replace')})
    # The D: audit is replay-safe across the PostgreSQL transaction boundary:
    # first_line identifies genuine later duplicate source lines, not retries.
    with reader.audit:
        reader.audit.executemany('INSERT OR IGNORE INTO source_ids(arxiv_id,first_line) VALUES(?,?)',identities)
        reader.audit.executemany('INSERT OR IGNORE INTO matched_ids(arxiv_id,first_line,first_submitted_at,categories,date_status) VALUES(?,?,?,?,?)',matched)
    first_lines={}
    ids=list(dict.fromkeys(item[0] for item in identities))
    for offset in range(0,len(ids),800):
        batch_ids=ids[offset:offset+800]
        first_lines.update(reader.audit.execute('SELECT arxiv_id,first_line FROM source_ids WHERE arxiv_id IN ('+','.join('?' for _ in batch_ids)+')',batch_ids).fetchall())
    duplicates=sum(first_lines[value]!=line for value,line in identities)
    return {'candidates':selected,'errors':errors,'identities':identities,'stats':stats,'duplicates':duplicates,
            'lines':count,'bytes':raw_bytes,'last_line_sha256':last_hash,'eof':reader.offset==reader.info.file_size}

def write_candidate_batch(asset,candidates):
    if not candidates:return None
    content=b''.join((json.dumps(item,ensure_ascii=False,separators=(',',':'))+'\n').encode('utf-8') for item in candidates)
    raw=gzip.compress(content,compresslevel=1,mtime=0);digest=_sha(raw)
    directory=_approved(stored_path(asset['archive_path']).resolve().parent/'candidate-batches'/asset['id'])
    directory.mkdir(parents=True,exist_ok=True);path=directory/(digest+'.jsonl.gz')
    if path.exists():
        if _sha(path.read_bytes())!=digest:raise acquisition.AcquisitionError('Existing immutable candidate batch hash differs; preserved',code='snapshot_batch_conflict')
    else:
        # Publish a complete file atomically without replacing an existing file.
        # A crash may retain our new .partial file, but cannot leave the content
        # address pointing to a half-written gzip file on the next dispatch.
        fd,temporary=tempfile.mkstemp(prefix=digest+'.',suffix='.partial',dir=directory)
        try:
            with os.fdopen(fd,'wb') as out:out.write(raw);out.flush();os.fsync(out.fileno())
            os.link(temporary,path)
        except FileExistsError:
            if _sha(path.read_bytes())!=digest:raise
        else:
            # This is only the unique temporary name created above, never a
            # pre-existing user file; the immutable hard link remains in place.
            Path(temporary).unlink()
    return {'candidate_path':str(path),'candidate_sha256':digest,'candidate_content_sha256':_sha(content),
            'candidate_count':len(candidates),'candidate_format':FORMAT}

def write_candidate_batches(asset,candidates):
    """Retain every source observation with unique canonical keys per COPY page."""
    groups=[];seen=set();group=[]
    for candidate in candidates:
        key=candidate['candidate_key']
        if key in seen:
            groups.append(group);group=[];seen=set()
        group.append(candidate);seen.add(key)
    if group:groups.append(group)
    return [write_candidate_batch(asset,group) for group in groups]

def _finish_audit(asset,scan):
    """Repairable EOF receipt; its counts come from source IDs, never local L1."""
    cursor=scan['cursor'];path=_approved(cursor['audit_path'])
    with closing(sqlite3.connect(path,timeout=30)) as audit:
        sha=audit.execute("SELECT value FROM scan_meta WHERE key='archive_sha256'").fetchone()
        if not sha or sha[0]!=asset['archive_sha256']:
            raise acquisition.AcquisitionError('Source identity audit SHA does not match verified archive',code='snapshot_audit_conflict')
        counts={'source_unique_ids':audit.execute('SELECT count(*) FROM source_ids').fetchone()[0],
                'selected_unique_ids':audit.execute('SELECT count(*) FROM matched_ids').fetchone()[0],
                'source_lines':scan['total_records'],'parse_failures':scan['unparsed_records'],
                'duplicate_source_lines':scan['duplicate_records'],'unknown_date_records':scan['unknown_date_records']}
        category_month=[{'category':row[0],'first_submission_month':row[1],'source_unique_ids':row[2]}
            for row in audit.execute("""SELECT category.value,coalesce(substr(first_submitted_at,1,7),'unknown'),count(*)
                 FROM matched_ids,json_each(matched_ids.categories) AS category
                 GROUP BY category.value,coalesce(substr(first_submitted_at,1,7),'unknown') ORDER BY 1,2""")]
        values={'scan_complete':'true','scan_final_line':str(scan['line_number']),
                'scope':json.dumps(cursor['target_scope'],sort_keys=True),
                'observed_scoped_counts':json.dumps(cursor['stats'],sort_keys=True),
                'source_identity_counts':json.dumps(counts,sort_keys=True),
                'source_category_month_counts':json.dumps(category_month,sort_keys=True),
                'coverage_boundary':'Complete verified historical archive scan only; source tail and independent comparison remain separate.'}
        for key,value in values.items():
            audit.execute('INSERT INTO scan_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,value))
        audit.commit()
    return counts

def process(task):
    asset=store.one('SELECT * FROM bulk_snapshot_assets WHERE id=%s',(task['payload']['snapshot_id'],))
    if not asset or asset['state']!='verified' or not asset['verified_at']:
        raise acquisition.AcquisitionError('Snapshot source verification is incomplete',code='snapshot_not_verified')
    with store.connection() as conn:
        conn.execute('INSERT INTO bulk_snapshot_scans(id,snapshot_id) VALUES(%s,%s) ON CONFLICT DO NOTHING',(task['id'],asset['id']))
    scan=store.one('SELECT * FROM bulk_snapshot_scans WHERE id=%s',(task['id'],))
    if scan['snapshot_id']!=asset['id']:raise ValueError('Scan checkpoint belongs to another snapshot')
    if scan['state'] in ('completed','completed_with_gaps'):
        _finish_audit(asset,scan)
        store.one('''UPDATE pipeline_queue SET state=%s,cursor=%s,error=NULL,claimed_by=NULL,
            completed_at=coalesce(completed_at,now()) WHERE id=%s RETURNING id''',(scan['state'],Jsonb(scan['cursor']),task['id']))
        return scan['cursor']
    cursor=dict(scan['cursor']);offset=int(cursor.get('member_byte_offset',0));line=int(scan['line_number'])
    scope={'categories':list(task['payload'].get('categories') or asset['source_manifest'].get('target_categories') or history.CORE+history.CROSS+history.SCIENCE),
           'start_date':task['payload'].get('start_date',history.START),'end_date':task['payload'].get('end_date',history.END)}
    if date.fromisoformat(scope['start_date'])>date.fromisoformat(scope['end_date']):raise ValueError('Snapshot target interval reversed')
    scope['categories']=sorted(set(scope['categories']))
    if cursor.get('target_scope') and cursor['target_scope']!=scope:
        raise acquisition.AcquisitionError('Snapshot scope changed after checkpoint; create a distinct scan instead',code='snapshot_scope_changed')
    reader=_reader(task['id'],asset,offset,line)
    try:
        with reader.lock:
            reader.check();limit=max(1,min(20000,int(task['payload'].get('batch_lines',BATCH_LINES))))
            frozen=reader.audit.execute("SELECT value FROM scan_meta WHERE key='scope'").fetchone()
            encoded_scope=json.dumps(scope,sort_keys=True)
            if frozen and frozen[0]!=encoded_scope:
                raise acquisition.AcquisitionError('Existing snapshot identity audit has another frozen scope; preserved',code='snapshot_scope_changed')
            if not frozen:
                with reader.audit:reader.audit.execute("INSERT INTO scan_meta(key,value) VALUES('scope',?)",(encoded_scope,))
            found=_batch(reader,asset,scope,limit)
            packets=write_candidate_batches(asset,found['candidates'])
            totals=dict(cursor.get('stats') or {})
            for field in ('categories','months'):
                accumulated=dict(totals.get(field) or {})
                for key,value in found['stats'][field].items():accumulated[key]=accumulated.get(key,0)+value
                totals[field]=accumulated
            totals['missing_v1_all_records']=int(totals.get('missing_v1_all_records',0))+found['stats']['missing_v1_all_records']
            updated={'line_number':reader.line_number,'member_byte_offset':reader.offset,'stats':totals,
                     'audit_path':str(reader.audit_path),'snapshot_id':asset['id'],'archive_sha256':asset['archive_sha256'],'target_scope':scope,
                     'source_total_is_scan_observation_not_local_database_denominator':True}
            errors_total=scan['unparsed_records']+len(found['errors']);duplicate_total=scan['duplicate_records']+found['duplicates']
            state=('completed_with_gaps' if errors_total or duplicate_total else 'completed') if found['eof'] else 'queued'
            coverage={'provider':SOURCE,'source_url':_source_url(asset['source_manifest']),'snapshot_asset_id':asset['id'],
              'snapshot_version':asset['source_manifest'].get('dataset_version',310),'archive_sha256':asset['archive_sha256'],
              'member':asset['member_name'],'line_start':line+1,'line_end':reader.line_number,'member_byte_offset':offset,
              'source_metadata_updated_at':asset['source_manifest'].get('metadata_updated_at'),'target_scope':scope,
              'all_matching_records_kept':True,'model_filter_applied':False,'whole_task_item_limit':None,
              'boundary':'Verified historical snapshot only. OAI tail, independent population comparison, normalization and relevance checks remain separate.'}
            with store.connection() as conn:
                live=conn.execute('SELECT * FROM bulk_snapshot_scans WHERE id=%s FOR UPDATE',(task['id'],)).fetchone()
                if live['line_number']!=line or int(live['cursor'].get('member_byte_offset',0))!=offset:
                    raise ValueError('Scan checkpoint changed during dispatch; refuse an out-of-order handoff')
                conn.execute("""INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role)
                    VALUES(%s,'backfill','pipeline_managed','official_snapshot_metadata',%s,%s,'pipeline_reference') ON CONFLICT DO NOTHING""",
                    (task['id'],Jsonb({'provider':SOURCE,'snapshot_id':asset['id']}),Jsonb({'whole_task_item_limit':None,'batch_lines':limit})))
                if packets:
                    ids=[{'arxiv_id':item['metadata']['canonical_arxiv_id'],'first_line':item['metadata']['snapshot_line_number']} for item in found['candidates']]
                    conn.execute('''INSERT INTO bulk_snapshot_record_ids(snapshot_id,arxiv_id,first_line)
                       SELECT %s,x.arxiv_id,min(x.first_line) FROM jsonb_to_recordset(%s) AS x(arxiv_id text,first_line bigint)
                       GROUP BY x.arxiv_id ON CONFLICT DO NOTHING''',(asset['id'],Jsonb(ids)))
                    for packet in packets:
                        history.enqueue(conn,'normalization','bulk_metadata_page','bulk-metadata:'+task['id']+':'+str(line)+':'+packet['candidate_sha256'],
                           {**packet,'job_id':task['id'],'snapshot_id':asset['id'],'archive_sha256':asset['archive_sha256'],
                            'member_name':asset['member_name'],'coverage':coverage,'priority':task['payload'].get('priority')})
                if found['errors']:
                    history.enqueue(conn,'normalization','parse_quarantine','snapshot-quarantine:'+task['id']+':'+str(line),
                       {'records':found['errors'],'source_url':coverage['source_url'],'coverage':coverage})
                unknown=sum(item['metadata']['first_submitted_at'] is None for item in found['candidates'])
                conn.execute('''UPDATE bulk_snapshot_scans SET line_number=%s,batch_count=batch_count+1,total_records=total_records+%s,
                   matched_records=matched_records+%s,unknown_date_records=unknown_date_records+%s,
                   unparsed_records=unparsed_records+%s,duplicate_records=duplicate_records+%s,cursor=%s,state=%s,error=NULL,
                   last_heartbeat=now(),completed_at=CASE WHEN %s THEN now() ELSE NULL END WHERE id=%s''',
                   (reader.line_number,found['lines'],len(found['candidates']),unknown,len(found['errors']),found['duplicates'],
                    Jsonb(updated),state,found['eof'],task['id']))
                conn.execute("""UPDATE pipeline_queue SET state=%s,cursor=%s,error=NULL,claimed_by=NULL,next_run_at=now(),
                    completed_at=CASE WHEN %s THEN now() ELSE NULL END WHERE id=%s""",(state,Jsonb(updated),found['eof'],task['id']))
                conn.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'historical','official_snapshot_batch_scanned',%s,%s)",
                    (task['id'],state,Jsonb({'lines_processed':found['lines'],'line_number':reader.line_number,'matched_records':len(found['candidates']),
                    'unknown_date_records':unknown,'parse_failures':len(found['errors']),'duplicates':found['duplicates'],
                    'source_metadata_updated_at':asset['source_manifest'].get('metadata_updated_at'),'snapshot_only_not_current_complete':True})))
            if found['eof']:
                finished=store.one('SELECT * FROM bulk_snapshot_scans WHERE id=%s',(task['id'],))
                _finish_audit(asset,finished)
                close_reader(task['id'])
            return updated
    except Exception:
        close_reader(task['id']);raise
