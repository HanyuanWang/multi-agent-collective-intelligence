"""Apple's complete no-JS publication catalog, verified against server JSON.

This proves a frozen official catalog, not every unlisted company output. Dates
are website publication dates; original arXiv submissions are not inferred.
"""
import json,math,re
from datetime import date
from urllib.parse import urljoin,urlsplit
from bs4 import BeautifulSoup
from . import acquisition

URL='https://machinelearning.apple.com/research/'
SOURCE_ID='9dc03ebbefe9bcb2db01c7fa'
VERSION='apple-official-publication-catalog-1'


def parse(response,start,end):
    parts=urlsplit(response['url'])
    if parts.scheme!='https' or parts.hostname!='machinelearning.apple.com' or parts.path.rstrip('/')!='/research':
        raise ValueError('Exact official Apple publication catalog required')
    lower=date.fromisoformat(start);upper=date.fromisoformat(end)
    if lower>upper:raise ValueError('Date scope reversed')
    soup=BeautifulSoup(response['body'],'html.parser')
    scripts=soup.find_all('script',id='__NEXT_DATA__',type='application/json')
    if len(scripts)!=1:raise ValueError('Official catalog server data missing or ambiguous')
    data=json.loads(scripts[0].string or scripts[0].get_text());page=data['props']['pageProps'];posts=page['posts']
    if page.get('title')!='Publications' or not isinstance(posts,list) or not posts:
        raise ValueError('Official full Publications scope not established')
    if 'All publications' not in soup.get_text(' ',strip=True):raise ValueError('All-publications heading absent')
    ids=set();urls=set();validated=[]
    for offset,post in enumerate(posts):
        if (post.get('type')!='paper' or not isinstance(post.get('documentId'),str) or not post['documentId']
            or not isinstance(post.get('slug'),str) or not re.fullmatch(r'[A-Za-z0-9_.~-]+',post['slug'])
            or post['slug'] in ('.','..') or not isinstance(post.get('title'),str) or not post['title'].strip()):
            raise ValueError('Catalog contains an unsupported/unidentified source record; no silent drop')
        day=date.fromisoformat(post['published'])
        if day.isoformat()!=post['published']:raise ValueError('Exact source ISO publication day required')
        identifier='apple:'+post['documentId'];url=urljoin(URL,post['slug'])
        if identifier in ids or url in urls:raise ValueError('Duplicate catalog identity or paper URL')
        ids.add(identifier);urls.add(url);validated.append((offset,post,identifier,url,day))
    # The source includes an initial paginated list and a complete no-JS list.
    # Its complete DOM identities must exactly match the entire server array.
    groups=[]
    for group in soup.select('ul.article-list'):
        entries={urljoin(URL,a['href']).rstrip('/') for a in group.find_all('a',href=True)}&urls
        if entries:groups.append(entries)
    if not groups or urls not in groups:raise ValueError('Complete no-JS paper identities disagree with server array')
    page_size=min(map(len,groups));claims={int(v) for v in re.findall(r'Showing\s+page\s+\d+\s+of\s+(\d+)',soup.get_text(' ',strip=True))}
    if claims!={math.ceil(len(posts)/page_size)}:raise ValueError('Native page-count evidence does not establish a complete server array')
    candidates=[];selected=[];outside=[]
    for offset,post,identifier,url,day in validated:
        if not lower<=day<=upper:
            outside.append({'source_identifier':identifier,'publication_date':str(day),'source_record_index':offset})
            continue
        selected.append(identifier)
        pointer='/props/pageProps/posts/'+str(offset)
        proof={key:response[key] for key in ('raw_sha256','raw_path','fetched_at')}
        proof.update(source_url=URL,source_version='sha256:'+response['raw_sha256'],
          quote=post['published'],locator={'type':'json_pointer','pointer':pointer+'/published','document_id':post['documentId']},
          basis='official_paper_catalog_publication_day_not_arxiv_first_submission')
        raw_authors=post.get('authorsOrdered') or ''
        names=[name.strip() for name in raw_authors.split(',') if name.strip()]
        body=post.get('body') if isinstance(post.get('body'),str) else ''
        candidates.append({'url':url,'kind':'paper','title':post['title'],
          'metadata':{'source_identifier':identifier,'title':post['title'],'metadata_source':VERSION,
            'source_id':SOURCE_ID,'source_url':URL,'official_publication_catalog_url':URL,
            'source_version':'sha256:'+response['raw_sha256'],'raw_sha256':response['raw_sha256'],'raw_path':response['raw_path'],
            'last_synced_at':response['fetched_at'],'publication_date':str(day),'publication_date_precision':'day',
            'publication_date_evidence':proof,'publication_status':'official_institution_paper_catalog',
            'first_submitted_at':None,'arxiv_id':None,'version_at':None,'html_url':url,'pdf_url':None,
            'authors':[{'name':name,'identity_status':'unverified_source_name'} for name in names],
            'authors_ordered_source_literal':raw_authors,'source_authors':post.get('authors'),
            'abstract':BeautifulSoup(body,'html.parser').get_text(' ',strip=True) or post.get('description'),
            'venue':'; '.join(str(e.get('name','')) for e in post.get('events',[]) if isinstance(e,dict)),
            'categories':[],'content_status':'metadata_only','fulltext_analyzed':False,
            'metadata_locator':{'type':'json_pointer','pointer':pointer,'document_id':post['documentId']},
            'claim_boundary':'Official source lists this paper; no company IP, complete author identity or independent experimental reproduction inferred'}})
    coverage={'provider':'apple_publication_catalog','endpoint':URL,'raw_sha256':response['raw_sha256'],
      'raw_path':response['raw_path'],'checked_at':response['fetched_at'],'source_document_record_count':len(posts),
      'complete_dom_and_json_source_ids_match':True,'source_page_count':next(iter(claims)),
      'observed_first_page_size':page_size,'source_total':len(selected),'target_start':start,'target_end':end,
      'source_total_basis':'Filtered identities in the complete official source catalog JSON/DOM; never local candidate counts',
      'excluded_by_explicit_source_publication_day':outside,'source_identity_verified':False,
      'beyond_official_catalog_company_completeness_claimed':False,'model_filter_applied':False,'unparsed_entries':[],**acquisition.response_provenance(response)}
    return {'candidates':candidates,'source_ids':selected,'coverage':coverage,'cursor':{'catalog_complete':True},'exhausted':True}


def seed():
    from psycopg.types.json import Jsonb
    from . import history,monitor_store as ms,store
    scope={'provider':'apple_publication_catalog','url':URL,'target_start':history.START,'target_end':history.END,
      'source_profile_version':VERSION,'source_scope':'frozen official complete Publications catalog'}
    identity=VERSION+':'+ms.digest(scope)
    with store.connection() as conn:
        task=history.enqueue(conn,'historical','official_inventory',identity,{'registry_source_id':SOURCE_ID,'scope':scope,
          'priority':'user_requested','target_start':history.START,'target_end':history.END})
        conn.execute('''INSERT INTO source_history_inventories(id,identity_key,source_id,task_id,provider,target_start,target_end,scope)
          VALUES(%s,%s,%s,%s,'apple_publication_catalog',%s,%s,%s) ON CONFLICT(identity_key) DO NOTHING''',
          (store.identifier(),identity,SOURCE_ID,task,history.START,history.END,Jsonb(scope)))
    return task
