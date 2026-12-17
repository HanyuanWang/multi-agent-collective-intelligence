# Complete enumeration of DeepMind's explicit selected-publications catalog only.
import hashlib,math,re
from datetime import datetime
from pathlib import Path
from .storage_paths import stored_path
from datetime import date
from urllib.parse import urljoin,urlsplit
from bs4 import BeautifulSoup
from . import acquisition
URL='https://deepmind.google/research/publications/'
SOURCE_ID='a96b0e17267c6e657fef2a99'
VERSION='deepmind-selected-publications-1'
MONTHS={name:i+1 for i,name in enumerate(('January','February','March','April','May','June','July','August','September','October','November','December'))}


def endpoint(page=1):
    if not isinstance(page,int) or isinstance(page,bool) or page<1:raise ValueError('Invalid catalog page number')
    return URL if page==1 else URL+'page/'+str(page)+'/'



def acquire(scope,cursor):
    url=endpoint(cursor.get('page',1));snapshot=(scope.get('frozen_source_snapshots') or {}).get(url)
    if not snapshot:
        try:response=acquisition.fetch(url,12_000_000)
        except acquisition.AcquisitionError as error:
            error.args=(str(error)+'; requested_url='+url,)
            raise
        return dict(response,source_acquisition_mode='live_HTTP',new_HTTP_request_performed=True)
    if snapshot.get('url')!=url:raise ValueError('Frozen snapshot must match exact official page URL')
    path=stored_path(snapshot['raw_path']);wire=snapshot['wire_source'];wire_path=stored_path(wire['raw_path'])
    if not acquisition.allowed_raw_path(path) or not acquisition.allowed_raw_path(wire_path):raise ValueError('Frozen source outside configured raw roots')
    body=path.read_bytes();wire_body=wire_path.read_bytes()
    if len(body)>12_000_000 or len(wire_body)>12_000_000:raise ValueError('Frozen source exceeds page byte budget')
    if hashlib.sha256(body).hexdigest()!=snapshot['raw_sha256'] or hashlib.sha256(wire_body).hexdigest()!=wire['raw_sha256']:raise ValueError('Frozen primary source SHA mismatch')
    if acquisition._decode_content(wire_body,wire['content_encoding'],12_000_000)!=body:raise ValueError('Frozen wire does not reproduce decoded primary source')
    observed=datetime.fromisoformat(snapshot['fetched_at'].replace('Z','+00:00'))
    if observed.tzinfo is None:raise ValueError('Original source observation time must retain timezone')
    return dict(snapshot,body=body,original_url=url,source_acquisition_mode='explicit_frozen_primary_snapshot',
      new_HTTP_request_performed=False,source_snapshot_replayed_at=acquisition.utcnow())


def parse(response,start,end,cursor=None):
    cursor=cursor or {};number=cursor.get('page',1);parts=urlsplit(response['url'])
    if not isinstance(number,int) or isinstance(number,bool) or number<1:raise ValueError('Invalid catalog page cursor')
    if parts.scheme!='https' or parts.netloc!='deepmind.google' or response['url']!=endpoint(number):
        raise ValueError('Exact official DeepMind selected-publications page required')
    lower=date.fromisoformat(start);upper=date.fromisoformat(end)
    if lower>upper:raise ValueError('Date scope reversed')
    soup=BeautifulSoup(response['body'],'html.parser');main=soup.find('main')
    if not main or not main.find('h1') or main.find('h1').get_text(' ',strip=True)!='Publications':raise ValueError('Publication catalog heading missing')
    description=main.select_one('.section-title__description')
    if not description or 'selection of our recent research' not in description.get_text(' ',strip=True):raise ValueError('Official selected-publications scope boundary missing')
    counts=main.select('.publication-count__text')
    if len(counts)!=1:raise ValueError('Unambiguous source publication count required')
    match=re.fullmatch(r'([0-9,]+) publications',counts[0].get_text(' ',strip=True))
    if not match:raise ValueError('Source publication count is not explicit')
    total=int(match[1].replace(',',''));entries=main.select('li.list-group__item')
    size=cursor.get('page_size',len(entries))
    if not total or not size or not entries:raise ValueError('Nonempty official source catalog expected')
    max_page=math.ceil(total/size)
    declared_pages={1,number}
    for anchor in main.select('a[href]'):
        m=re.fullmatch(r'/research/publications/page/(\d+)/',anchor['href'])
        if m:declared_pages.add(int(m[1]))
    if max(declared_pages)!=max_page or number>max_page:raise ValueError('Explicit source pagination does not match declared publication count')
    if cursor.get('source_total',total)!=total or cursor.get('source_max_page',max_page)!=max_page:
        raise acquisition.AcquisitionError('Official publication catalog count changed during pagination; old pages retained, new reference required',code='catalog_reference_changed')
    if len(entries)!=min(size,total-(number-1)*size):raise ValueError('Source catalog page is partial; no inferred missing records')
    ids=[];candidates=[];outside=[];source_records=[]
    for index,item in enumerate(entries):
        links=item.select('a.list-group__link');days=item.select('.list-group__date');titles=item.select('.list-group__description')
        if len(links)!=1 or len(days)!=1 or len(titles)!=1:raise ValueError('Unparsed official publication row')
        target=urljoin(URL,links[0].get('href',''));target_parts=urlsplit(target)
        record=re.fullmatch(r'/research/publications/(\d+)/',target_parts.path)
        if target_parts.scheme!='https' or target_parts.netloc!='deepmind.google' or target_parts.query or not record:raise ValueError('Unverified publication URL')
        identifier='deepmind:'+record[1];title=titles[0].get_text(' ',strip=True);literal_day=days[0].get_text(' ',strip=True)
        date_match=re.fullmatch(r'(\d{1,2}) ([A-Za-z]+) (\d{4})',literal_day)
        if not title or not date_match or date_match[2] not in MONTHS:raise ValueError('Exact source publication day or title is missing')
        day=date(int(date_match[3]),MONTHS[date_match[2]],int(date_match[1]))
        if identifier in ids:raise ValueError('Duplicate source publication identity on page')
        ids.append(identifier);locator={'type':'css','selector':'main li.list-group__item:nth-of-type('+str(index+1)+') .list-group__date','source_record_id':record[1]}
        source_records.append({'source_identifier':identifier,'url':target,'title':title,'publication_date':str(day),'date_literal':literal_day,'record_index':index})
        if not lower<=day<=upper:
            outside.append({'source_identifier':identifier,'publication_date':str(day),'record_index':index});continue
        proof={key:response[key] for key in ('raw_sha256','raw_path','fetched_at')}
        proof.update(source_url=response['url'],source_version='sha256:'+response['raw_sha256'],quote=literal_day,locator=locator,
          basis='official_paper_catalog_publication_day_not_arxiv_first_submission')
        candidates.append({'url':target,'kind':'paper','title':title,'metadata':{
          'source_identifier':identifier,'metadata_source':VERSION,'source_id':SOURCE_ID,'source_url':response['url'],'official_publication_catalog_url':URL,
          'source_version':'sha256:'+response['raw_sha256'],'raw_sha256':response['raw_sha256'],'raw_path':response['raw_path'],
          'last_synced_at':response['fetched_at'],'publication_date':str(day),'publication_date_precision':'day','publication_date_evidence':proof,
          'publication_status':'official_institution_paper_catalog','first_submitted_at':None,'arxiv_id':None,'version_at':None,
          'authors':[],'author_metadata_status':'not_provided_by_catalog','categories':[],'content_status':'metadata_only','fulltext_analyzed':False,
          'metadata_locator':locator,'claim_boundary':'Official selected-publications catalog; all unlisted organization works, author identity and independent experimental reproduction are not verified'}})
    coverage={'provider':'deepmind_publication_catalog','endpoint':response['url'],'raw_sha256':response['raw_sha256'],'raw_path':response['raw_path'],
      'checked_at':response['fetched_at'],'source_total':total,'source_count_locator':{'type':'css','selector':'main .publication-count__text','quote':counts[0].get_text(' ',strip=True)},
      'page_number':number,'source_max_page':max_page,'page_size':size,'declared_pagination_pages':sorted(declared_pages),'source_record_count':len(entries),
      'source_records':source_records,'target_source_ids':[c['metadata']['source_identifier'] for c in candidates],
      'excluded_by_explicit_source_publication_day':outside,'target_start':start,'target_end':end,
      'source_total_basis':'Explicit upstream selected-publication catalog count, including records outside target period; never local candidate count',
      'source_scope_boundary':description.get_text(' ',strip=True),'all_unlisted_organization_works_verified':False,
      'metadata_only':True,'model_filter_applied':False,'unparsed_entries':[],'source_acquisition_mode':response.get('source_acquisition_mode','live_HTTP'),'new_HTTP_request_performed':response.get('new_HTTP_request_performed',True),'source_snapshot_replayed_at':response.get('source_snapshot_replayed_at'),**acquisition.response_provenance(response)}
    return {'candidates':candidates,'source_ids':ids,'coverage':coverage,
      'cursor':{'page':number+1,'page_size':size,'source_total':total,'source_max_page':max_page},'exhausted':number==max_page}


def seed():
    from psycopg.types.json import Jsonb
    from . import history,monitor_store as ms,store
    scope={'provider':'deepmind_publication_catalog','url':URL,'target_start':history.START,'target_end':history.END,
      'source_profile_version':VERSION,'source_scope':'Exact official selected-publications catalog; not all unlisted company works'}
    identity=VERSION+':'+ms.digest(scope)
    with store.connection() as conn:
        task=history.enqueue(conn,'historical','official_inventory',identity,{'registry_source_id':SOURCE_ID,'scope':scope,
          'priority':'user_requested','target_start':history.START,'target_end':history.END})
        conn.execute('''INSERT INTO source_history_inventories(id,identity_key,source_id,task_id,provider,target_start,target_end,scope)
          VALUES(%s,%s,%s,%s,'deepmind_publication_catalog',%s,%s,%s) ON CONFLICT(identity_key) DO NOTHING''',
          (store.identifier(),identity,SOURCE_ID,task,history.START,history.END,Jsonb(scope)))
    return task
