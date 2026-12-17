"""Official ACL website catalog -> durable volume exports, without GitHub API.

This is a separate public distribution of the same publisher metadata, not an
attempt to evade a GitHub rate limit. Actual papers are parsed by the existing
proceedings connector and its mature BibTeX/XML/YAML libraries. The website
catalog is a frozen source snapshot, not a claim to all NLP/AI publications.
"""
from __future__ import annotations
import re
from urllib.parse import urljoin,urlsplit
from bs4 import BeautifulSoup
from psycopg.types.json import Jsonb
from . import acquisition,history,monitor_store as ms,store

ACL='https://aclanthology.org/'
VERSION='acl-public-catalog-1'

def _official(url):
    parts=urlsplit(url)
    if parts.scheme!='https' or parts.hostname!='aclanthology.org' or parts.username or parts.password:
        raise acquisition.AcquisitionError('Only the official ACL Anthology website is allowed',code='invalid_scope')
    return parts

def _source(response):
    return {key:response.get(key) for key in ('url','raw_sha256','raw_path','fetched_at')}

def _soup(response):
    _official(response['url'])
    soup=BeautifulSoup(response['body'],'html.parser')
    title=soup.title.get_text(' ',strip=True) if soup.title else ''
    if re.search(r'access denied|captcha|just a moment|forbidden',title,re.I):
        raise acquisition.AcquisitionError('ACL catalog is an access challenge, not an empty catalog',code='access_restricted')
    return soup

def parse_catalog(response,years):
    """Read every actual target-year event href from the complete static catalog."""
    soup=_soup(response);years={str(value) for value in years};events={}
    for anchor in soup.find_all('a',href=True):
        url=urljoin(response['url'],anchor['href']);parts=urlsplit(url)
        match=re.fullmatch(r'/events/([^/]+)-(20\d{2})/?',parts.path)
        if parts.hostname!='aclanthology.org' or not match or match[2] not in years:continue
        canonical='https://aclanthology.org'+parts.path.rstrip('/')+'/'
        events[canonical]={'url':canonical,'year':match[2],'event_id':match[1]+'-'+match[2],
                           'link_text':anchor.get_text(' ',strip=True)}
    if not events:
        raise acquisition.AcquisitionError('Official ACL catalog has no target-year event links',code='acl_catalog_empty')
    return {'events':sorted(events.values(),key=lambda item:item['url']),'source':_source(response),
      'requested_years':sorted(years),'event_count':len(events),
      'boundary':'Every matching href from this frozen official website catalog; event-year is not arXiv first-submission date. No claim about omitted/unpublished/outside-provider work.'}

def parse_event(response,years):
    soup=_soup(response);years={str(value) for value in years};volumes={}
    for anchor in soup.find_all('a',href=True):
        url=urljoin(response['url'],anchor['href']);parts=urlsplit(url)
        match=re.fullmatch(r'/(?:volumes/)?(20\d{2}\.[a-z0-9-]+)/?',parts.path)
        if parts.hostname!='aclanthology.org' or not match or match[1][:4] not in years:continue
        # Prefer the publisher's explicit volume URL; all redirects stay checked.
        canonical='https://aclanthology.org/volumes/'+match[1]+'/'
        context=anchor.parent.get_text(' ',strip=True) if anchor.parent else anchor.get_text(' ',strip=True)
        count=re.search(r'(\d[\d,]*)\s+papers?\b',context)
        volumes[canonical]={'url':canonical,'volume_id':match[1],'title':anchor.get_text(' ',strip=True),
           'catalog_entries_reported':int(count[1].replace(',','')) if count else None,
           'evidence':{'source_url':response['url'],'raw_sha256':response['raw_sha256'],
                       'quote':context,'locator':{'type':'html_link','href':anchor['href']}}}
    if not volumes:
        raise acquisition.AcquisitionError('Official ACL event has no matching volume links; keep it as a coverage gap',code='acl_event_empty')
    return {'volumes':sorted(volumes.values(),key=lambda item:item['url']),'source':_source(response),
            'volume_count':len(volumes),'boundary':'Catalog entry counts may include front matter. They are not a denominator for unique AI research works.'}

def _finish(conn,task,cursor):
    conn.execute("UPDATE pipeline_queue SET state='completed',cursor=%s,error=NULL,claimed_by=NULL,completed_at=now() WHERE id=%s",
                 (Jsonb(cursor),task['id']))

def process(task):
    payload=task['payload'];scope=payload['scope'];years=scope['years']
    current=store.one('SELECT cursor FROM pipeline_queue WHERE id=%s',(task['id'],))
    frozen=current['cursor'] if current else {}
    if frozen.get('event_manifest_frozen') or frozen.get('event_enumerated'):
        # Replaying a committed dispatch cannot replace its frozen source scope
        # with a newer website view. A refresh needs a new task identity.
        with store.connection() as conn:_finish(conn,task,frozen)
        return frozen
    if task['kind']=='acl_manifest_expand':
        response=acquisition.fetch(scope.get('catalog_url',ACL),64_000_000)
        found=parse_catalog(response,years)
        with store.connection() as conn:
            children=[]
            for event in found['events']:
                key='acl-event-catalog:'+ms.digest([task['id'],event['url']])
                children.append(history.enqueue(conn,'historical','acl_manifest_event',key,
                    {'scope':scope,'manifest_task_id':task['id'],'event_url':event['url'],
                     'catalog_source':found['source'],'catalog_event':event}))
            cursor={'catalog':found,'event_tasks':children,'event_manifest_frozen':True,
                    'publisher_history_complete':False}
            _finish(conn,task,cursor)
            conn.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'historical','acl_website_catalog_frozen','completed',%s)",
                         (task['id'],Jsonb({'source':found['source'],'event_count':len(children),'all_matching_event_hrefs_kept':True,'publisher_history_complete':False})))
        return cursor
    if task['kind']!='acl_manifest_event':raise ValueError('Unknown public source task')
    _official(payload['event_url'])
    response=acquisition.fetch(payload['event_url'],64_000_000);found=parse_event(response,years)
    with store.connection() as conn:
        volume_tasks=[]
        for volume in found['volumes']:
            volume_scope={'provider':'acl_anthology','volume_url':volume['url'],'years':years,
              'target_start':scope['target_start'],'target_end':scope['target_end'],
              'website_catalog_source':payload['catalog_source'],'event_source':found['source'],
              'website_volume_evidence':volume['evidence'],'catalog_entries_reported':volume['catalog_entries_reported']}
            key='acl-website-volume:'+ms.digest([volume['url'],scope['target_start'],scope['target_end']])
            volume_tasks.append(history.enqueue(conn,'historical','proceedings_page',key,{'scope':volume_scope}))
        cursor={'event':found,'volume_tasks':volume_tasks,'manifest_task_id':payload['manifest_task_id'],
                'event_enumerated':True,'publisher_history_complete':False}
        _finish(conn,task,cursor)
        conn.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'historical','acl_event_volumes_enumerated','completed',%s)",
                     (task['id'],Jsonb({'source':found['source'],'volume_count':len(volume_tasks),'all_volume_hrefs_kept':True})))
    return cursor

def seed(start=history.START,end=history.END,years=(2024,2025,2026)):
    scope={'catalog_url':ACL,'years':list(years),'target_start':start,'target_end':end,
           'source_distribution':'official_acl_website_volume_bibtex','parser_version':VERSION}
    with store.connection() as conn:
        return history.enqueue(conn,'historical','acl_manifest_expand','acl-website-catalog:'+ms.digest(scope),{'scope':scope})

def summary(manifest_task_id):
    manifest=store.one('SELECT id,state,cursor,error FROM pipeline_queue WHERE id=%s',(manifest_task_id,))
    if not manifest:return {'state':'not_configured','publisher_history_complete':False}
    events=store.rows("SELECT id,state,cursor,error FROM pipeline_queue WHERE kind='acl_manifest_event' AND payload->>'manifest_task_id'=%s",(manifest_task_id,))
    volume_ids=sorted({value for event in events for value in event['cursor'].get('volume_tasks',[])})
    volumes=store.rows('SELECT id,state,error FROM pipeline_queue WHERE id=ANY(%s)',(volume_ids,)) if volume_ids else []
    frozen=manifest['cursor'].get('event_manifest_frozen',False)
    expected=len(manifest['cursor'].get('event_tasks',[]));event_done=sum(event['state']=='completed' for event in events)
    volume_done=sum(volume['state']=='completed' for volume in volumes)
    return {'manifest_task_id':manifest_task_id,'manifest_state':manifest['state'],'catalog_source':manifest['cursor'].get('catalog',{}).get('source'),
      'events_expected':expected,'events_created':len(events),'events_enumerated':event_done,
      'volumes_discovered':len(volumes),'volumes_processed':volume_done,
      'catalog_pagination_complete':bool(frozen and expected and event_done==expected and len(events)==expected),
      'volume_processing_complete':bool(volumes and len(volumes)==volume_done),
      'publisher_history_complete':False,'source_work_denominator':None,
      'event_gaps':[{'id':event['id'],'state':event['state'],'error':event['error']} for event in events if event['state']!='completed'],
      'boundary':'This is an auditable official website catalog, not proof that every AI/NLP work or every provider publication is in the catalog. Normalization and item-level dates still require validation.'}
