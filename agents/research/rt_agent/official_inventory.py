"""Durable official research frontiers and exact-ID metadata handoff.

An official listing is evidence that a source lists a work, not proof of company
IP. Paper affiliation evidence must be in that exact paper's author header.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from psycopg.types.json import Jsonb
from . import acquisition, arxiv_monitor, history, monitor_store as ms, research_search, store
from .paper_dedup import normalize_arxiv

VERSION='official-research-inventory-1'


def organizations():
    return json.loads((store.ROOT/'config/research_organizations.json').read_text('utf-8-sig'))['organizations']


def organization(identity):
    return next(item for item in organizations() if item['id']==identity)


def _url(value):
    parts=urlsplit(value)
    if parts.scheme!='https' or not parts.hostname or parts.username or parts.password:
        raise ValueError('Inventory requires explicit HTTPS source URLs')
    return parts


def _proof(response,quote,locator,target=None):
    proof={key:response[key] for key in ('raw_sha256','raw_path','fetched_at') if key in response}
    proof.update(source_url=response['url'],quote=quote,locator=locator,source_version='sha256:'+response['raw_sha256'],
                 transport='native_acquisition',metadata_only=True)
    if target:proof['target_url']=target
    return proof


def _aliases(entry,quote):
    return [alias for alias in entry.get('project_aliases',[]) if research_search.normalized(alias) in research_search.normalized(quote)]


def _project_proofs(entry,text,response):
    proofs=[]
    for alias in entry.get('project_aliases',[]):
        pattern=r'(?<!\w)'+re.escape(alias).replace(r'\ ',r'\s+')+r'(?!\w)'
        match=re.search(pattern,text,re.I)
        if match:
            proof=_proof(response,text[max(0,match.start()-80):min(len(text),match.end()+160)],
                         {'type':'html_text','char_start':max(0,match.start()-80),'char_end':min(len(text),match.end()+160)})
            proofs.append({'alias':alias,**proof})
    return proofs


def parse_page(org,response):
    """Inspect one acquired page. Never turn cited papers into affiliations."""
    soup=BeautifulSoup(response['body'],'html.parser')
    if re.search(r'access denied|just a moment|captcha|验证|forbidden',acquisition._title(soup),re.I):
        raise acquisition.AcquisitionError('Official research page is an access restriction or challenge',code='access_restricted')
    for node in soup(['script','style','noscript']):node.decompose()
    text=soup.get_text(' ',strip=True)
    links=acquisition._links(soup,response['url'])
    source_id=normalize_arxiv(response['url'])
    explicit=next((item for item in org.get('outputs',[]) if item.get('source_url','').rstrip('/')==response['url'].rstrip('/')),None)
    references=[];frontier=[];previews=[]
    if source_id:
        # Bibliography links cannot make all cited research company research.
        header=soup.select_one('.ltx_authors') or soup.select_one('.ltx_author')
        header_text=header.get_text(' ',strip=True) if header else text.split('Abstract',1)[0]
        if research_search.normalized(org['name']) in research_search.normalized(header_text):
            title=soup.find('h1');full_title=title.get_text(' ',strip=True) if title else ''
            quote=full_title+' '+header_text
            entry=explicit or {}
            project_proofs=_project_proofs(entry,text.split('References',1)[0],response)
            proof=_proof(response,header_text,{'type':'html','selector':'.ltx_authors'})
            proof['project_alias_evidence']=project_proofs
            references.append({'arxiv_id':source_id,'relation_type':'paper_affiliation',
                'evidence':proof,'project_aliases':[p['alias'] for p in project_proofs]})
        return {'references':references,'frontier':[],'previews':[],
                'coverage':{'source_url':response['url'],'all_link_count':len(links),'paper_header_verified':bool(references),'raw_sha256':response['raw_sha256']}}
    host=_url(org['website']).hostname
    if _url(response['url']).hostname!=host:
        raise ValueError('A company inventory must be hosted on its explicit official domain')
    prefixes=org.get('output_url_prefixes',[])
    roots={url.rstrip('/') for url in org['inventory_urls']}
    for link in links:
        identifier=normalize_arxiv(link['url'])
        if identifier:
            quote=link.get('context') or link.get('text') or link['url']
            entry=next((item for item in org.get('outputs',[]) if item.get('arxiv_id')==identifier),explicit or {})
            project_proofs=_project_proofs(entry,text,response)
            proof=_proof(response,quote,dict(link.get('locator',{}),type='html_link'),link['url'])
            proof['project_alias_evidence']=project_proofs
            references.append({'arxiv_id':identifier,'relation_type':'official_research_listing',
                'evidence':proof,'project_aliases':[p['alias'] for p in project_proofs]})
        target=_url(link['url']) if link['url'].startswith('https:') else None
        if target and target.hostname==host and any(link['url'].startswith(prefix) for prefix in prefixes) and link['url'].rstrip('/') not in roots:
            frontier.append(link['url'])
    if response['url'].rstrip('/') not in roots and not references:
        # A company research page without a paper URL remains a research output,
        # not an invented arXiv paper. Coarse dates stay coarse.
        title=soup.find('h1')
        if title:
            metadata={'source_url':response['url'],'source_name':org['name'],'source_organization_id':org['id'],
                      'source_version':'sha256:'+response['raw_sha256'],'raw_sha256':response['raw_sha256'],'raw_path':response['raw_path'],
                      'last_synced_at':response['fetched_at'],'publication_status':'research_preview' if 'research preview' in text.casefold() else 'official_research_page',
                      'first_submitted_at':None,'publication_date':None,'publication_date_precision':None,
                      'abstract':None,'content_status':'metadata_only','fulltext_analyzed':False,
                      'links':links,'metadata_locator':{'type':'html','selector':'h1'},'discovery':VERSION}
            if explicit and explicit.get('publication_date') and explicit.get('date_evidence_quote') in text:
                metadata.update(publication_date=explicit['publication_date'],publication_date_precision=explicit['date_precision'],
                    publication_date_evidence=_proof(response,explicit['date_evidence_quote'],{'type':'html','field':'publication_label'}))
            previews.append({'url':response['url'],'kind':'research_output','title':title.get_text(' ',strip=True),'metadata':metadata})
    return {'references':references,'frontier':sorted(set(frontier)),'previews':previews,
            'coverage':{'source_url':response['url'],'all_link_count':len(links),'paper_reference_count':len(references),
                        'research_output_count':len(previews),'raw_sha256':response['raw_sha256'],'whole_organization_history_verified':False}}


def _reference_job(task,org):
    return store.one('''INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role)
      VALUES(%s,'backfill','pipeline_managed','official_inventory',%s,%s,'pipeline_reference')
      ON CONFLICT(id) DO UPDATE SET id=excluded.id RETURNING *''',
      (task['id'],Jsonb({'provider':'official_inventory','organization_id':org['id']}),Jsonb({'whole_task_item_limit':None})))


def _finish(conn,task,state,cursor,delay=0):
    conn.execute('''UPDATE pipeline_queue SET state=%s,cursor=%s,error=NULL,claimed_by=NULL,
      next_run_at=now()+(%s*interval '1 second'),completed_at=CASE WHEN %s='completed' THEN now() ELSE NULL END WHERE id=%s''',
      (state,Jsonb(cursor),delay,state,task['id']))


def _enqueue_reference(conn,task,org,entity,ref):
    key=ms.digest([org['id'],ref['arxiv_id'],ref['relation_type'],ref['evidence']['source_url'],ref['evidence'].get('raw_sha256')])
    payload={'organization_id':org['id'],'entity_id':entity['id'],**ref}
    if task['payload'].get('priority'):payload['priority']=task['payload']['priority']
    fetch_key=ms.digest([org['id'],ref['arxiv_id'],ref['evidence'].get('fetched_at','')[:10]])
    history.enqueue(conn,'historical','official_inventory_fetch','official-paper:'+fetch_key,payload)
    history.enqueue(conn,'linking','official_inventory_associate','official-associate:'+key,payload)


def process_inventory(task):
    org=organization(task['payload']['organization_id']);cursor=dict(task.get('cursor') or {})
    if not cursor.get('frontier'):
        cursor={'frontier':list(dict.fromkeys(org['inventory_urls']+[entry['source_url'] for entry in org.get('outputs',[])])),
                'visited':[],'cycle_started_at':store.timestamp(),'cycle_pages':0,'cycle_references':0,'cycle_outputs':0}
    frontier=list(cursor['frontier']);url=frontier.pop(0)
    response=acquisition.fetch(url);found=parse_page(org,response)
    if url.rstrip('/') in {root.rstrip('/') for root in org['inventory_urls']} and org.get('outputs') and not (found['references'] or found['frontier']):
        raise acquisition.AcquisitionError('Known official research inventory returned no discoverable outputs; raw response retained',code='official_inventory_empty',retry_after=3600)
    job=_reference_job(task,org)
    saved=ms.save_page(job,{'candidates':found['previews'],'coverage':dict(found['coverage'],endpoint=response['url'])})
    visited=list(dict.fromkeys(cursor.get('visited',[])+[url]))
    frontier=list(dict.fromkeys(frontier+[link for link in found['frontier'] if link not in visited]))
    cursor.update(frontier=frontier,visited=visited,last_source={k:response[k] for k in ('url','raw_sha256','raw_path','fetched_at')},
       cycle_pages=cursor.get('cycle_pages',0)+1,cycle_references=cursor.get('cycle_references',0)+len(found['references']),
       cycle_outputs=cursor.get('cycle_outputs',0)+len(saved))
    complete=not frontier
    with store.connection() as conn:
        if saved:
            history.enqueue(conn,'normalization','metadata_page','official-previews:'+task['id']+':'+response['raw_sha256'],
              {'job_id':task['id'],'candidates':[item['candidate'] for item in saved],'coverage':found['coverage'],'priority':task['payload'].get('priority')})
        entity=research_search.register_organization(org['id'],org['name'],org['website'],org['aliases'],conn)
        for ref in found['references']:_enqueue_reference(conn,task,org,entity,ref)
        for item in saved:
            research_search.register_paper_reference(entity['id'],item['candidate_id'],
                _proof(response,item['candidate']['title'],{'type':'html','selector':'h1'},item['candidate']['url']),
                version_id=item['version_id'],conn=conn)
        if complete:cursor.update(last_success_at=store.timestamp(),whole_organization_history_verified=False)
        _finish(conn,task,'queued',cursor,org.get('interval_seconds',86400) if complete else 0)
    history.event(task['id'],'historical','official_inventory_page','completed' if complete else 'queued',
       dict(found['coverage'],frontier_remaining=len(frontier),cycle_complete=complete,not_all_org_papers_claimed=True))
    return found


def process_fetch(task):
    org=organization(task['payload']['organization_id']);job=_reference_job(task,org)
    found=arxiv_monitor.discover({'provider':'arxiv_api','ids':[task['payload']['arxiv_id']]},task.get('cursor') or {},limit=50)
    if not found['candidates']:
        raise acquisition.AcquisitionError('Exact official paper ID was not returned by arXiv metadata',code='official_paper_metadata_missing',retry_after=3600)
    with store.connection() as conn:
        history.enqueue(conn,'normalization','metadata_page','official-metadata:'+task['id']+':'+ms.digest(task.get('cursor') or {}),
            {'job_id':job['id'],'candidates':found['candidates'],'coverage':found.get('coverage',{}),'priority':task['payload'].get('priority')})
        _finish(conn,task,'completed' if found['exhausted'] else 'queued',found['cursor'])
    history.event(task['id'],'historical','official_exact_metadata','completed' if found['exhausted'] else 'queued',
       {'arxiv_id':task['payload']['arxiv_id'],'metadata_records':len(found['candidates']),'coverage':found.get('coverage',{})})
    return found


def process_associate(task):
    payload=task['payload'];paper=store.one('SELECT * FROM research_candidates WHERE candidate_key=%s',('arxiv:'+payload['arxiv_id'],))
    if not paper or not paper['current_metadata_version']:
        history.task_update(task,'retry_wait',error={'code':'awaiting_exact_metadata','arxiv_id':payload['arxiv_id']},delay=30)
        return
    research_search.register_paper_reference(payload['entity_id'],paper['id'],payload['evidence'],
       payload['relation_type'],payload.get('project_aliases',()),paper['current_metadata_version'])
    history.task_update(task,'completed',{'candidate_id':paper['id'],'metadata_version_id':paper['current_metadata_version']})
    history.event(task['id'],'linking','official_research_associated','completed',
       {'candidate_id':paper['id'],'organization_id':payload['organization_id'],'relation_type':payload['relation_type'],'not_company_ip_claim':True})


def process(task):
    if task['payload'].get('registry_source_id'):
        from .source_history_inventory import process as source_history_process
        return source_history_process(task)
    return {'official_inventory':process_inventory,'official_inventory_fetch':process_fetch,
            'official_inventory_associate':process_associate}[task['kind']](task)


def seed():
    with store.connection() as conn:
        return [history.enqueue(conn,'historical','official_inventory','official-inventory:'+org['id'],
                 {'organization_id':org['id']}) for org in organizations() if org.get('enabled',True)]
