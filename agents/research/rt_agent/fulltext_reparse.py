"""Resumable offline HTML parse upgrade; original versions and evidence retained."""
import copy,hashlib
from pathlib import Path
from .storage_paths import stored_path
from psycopg.types.json import Jsonb
from . import acquisition,history,store

KIND='fulltext_html_parse_upgrade'


def process(task):
    cursor=dict(task['cursor']);offset=int(cursor.get('offset',0));items=task['payload']['source_version_ids']
    if not 0<=offset<=len(items):raise ValueError('Invalid frozen parse-upgrade checkpoint')
    if offset==len(items):
        history.task_update(task,'completed',cursor);return
    source=store.one('SELECT * FROM artifact_versions WHERE id=%s',(items[offset],))
    if not source:raise ValueError('Frozen original source version missing')
    old=source['document'];path=stored_path(old.get('raw_path',''))
    if (old.get('content_status')!='fulltext_acquired' or old.get('coverage',{}).get('format')!='html'
            or not acquisition.allowed_raw_path(path) or not path.is_file()
            or hashlib.sha256(path.read_bytes()).hexdigest()!=source['raw_sha256']):
        raise ValueError('Original acquired HTML integrity failed; not reparsed')
    parse_url=next((asset.get('url') for asset in old.get('assets',[]) if asset.get('kind')=='html'),None)
    if not parse_url:
        parse_url=next((section.get('locator',{}).get('source_url') for section in old.get('sections',[]) if section.get('locator',{}).get('source_url')),old['source_url'])
    parsed=acquisition.parse_html(path.read_bytes(),parse_url,paper=True)
    existing=old.get('sections',[]);sections=parsed['sections']
    if sections[:len(existing)]!=existing:raise ValueError('Legacy sections changed; keep original and review separately')
    additions=sections[len(existing):]
    if any(s.get('locator',{}).get('type') not in ('html_code_listing','html_recovered_text') for s in additions):raise ValueError('Unexpected parse-upgrade section type')
    result={'source_version_id':source['id'],'artifact_id':source['artifact_id'],
        'old_sections':len(existing),'new_sections':len(sections),'sections_added':len(additions),
        'listing_sections_added':sum(s.get('locator',{}).get('type')=='html_code_listing' for s in additions),
        'recovered_text_sections_added':sum(s.get('locator',{}).get('type')=='html_recovered_text' for s in additions),
        'network_requests':0,'raw_sha256':source['raw_sha256'],
        'unreadable_code_listings':parsed['coverage'].get('unreadable_code_listings',[]),
        'parsed_source_coverage':parsed['coverage']}
    with store.connection() as c:
        q=c.execute('SELECT state,cursor FROM pipeline_queue WHERE id=%s FOR UPDATE',(task['id'],)).fetchone()
        if q['state'] in ('paused','cancelled','canceled'):return
        if q['cursor']!=cursor:raise ValueError('Parse-upgrade checkpoint advanced concurrently')
        current=c.execute('SELECT current_version FROM research_artifacts WHERE id=%s FOR UPDATE',(source['artifact_id'],)).fetchone()
        if current['current_version']!=source['id']:
            result.update(status='superseded_source_preserved',current_version_id=current['current_version'])
        elif not additions and not parsed['coverage'].get('unreadable_code_listings'):
            result.update(status='no_missing_dom_listings',current_version_id=source['id'])
        else:
            document=copy.deepcopy(old);document['sections']=sections
            document['coverage']=dict(document.get('coverage',{}),**parsed['coverage'])
            document['extractor_version']=acquisition.EXTRACTOR_VERSION
            document['parse_upgrade']={'original_version_id':source['id'],'raw_source_unchanged':True,
                'old_section_indices_preserved':True,'added_readable_source_sections':len(additions),'code_executed':False}
            extracted=copy.deepcopy(source['extraction'])
            extracted['extractor_version']='offline-listing-parse-upgrade-1'
            if extracted.get('coverage',{}).get('deep_analysis_complete'):
                extracted['analysis_status']='needs_review_added_source_text'
                extracted['coverage']=dict(extracted['coverage'],deep_analysis_complete=False,fulltext_all_chunks_read=False,semantic_review_complete=False)
                extracted['gaps']=list(extracted.get('gaps',[]))+['Newly recovered readable source text requires supplemental independent review; previous analysis retained in the original version']
            c.execute("""INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role)
                VALUES(%s,'backfill','pipeline_managed','offline_fulltext_parse',%s,%s,'historical') ON CONFLICT DO NOTHING""",
                (task['id'],Jsonb({'provider':'local_verified_raw_html','external_calls':0}),Jsonb({'whole_task_item_limit':None})))
            saved=store.ingest(document,extracted,task['id'],owned_connection=c)
            from .technical_analysis import enqueue
            enqueue(c,source['artifact_id'],saved['version_id'])
            history.enqueue(c,'linking','link_artifact','link:'+saved['version_id'],dict(saved,job_id=task['id']))
            result.update(status='parsed_source_upgraded',new_version_id=saved['version_id'])
        next_cursor=dict(cursor,offset=offset+1,total=len(items),results=list(cursor.get('results',[]))+[result])
        complete=offset+1==len(items)
        c.execute("UPDATE pipeline_queue SET state=%s,cursor=%s,error=NULL,claimed_by=NULL,next_run_at=now(),completed_at=CASE WHEN %s THEN now() ELSE NULL END WHERE id=%s",
            ('completed' if complete else 'queued',Jsonb(next_cursor),complete,task['id']))
        c.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'historical','offline_html_parse_verified','completed',%s)",
            (task['id'],Jsonb(result)))
    return result
