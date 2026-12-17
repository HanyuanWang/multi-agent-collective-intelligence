"""Uncapped, durable inventories for all original research-whitelist sources.

An enumerated author-name query is not a verified person identity. An exhausted
HTML link frontier is not a whole-organization denominator. Source pages and
their exact records are retained before normalization, with no top-k selection.
"""
from __future__ import annotations
from datetime import date
import json,re
from urllib.parse import parse_qs,quote,urljoin,urlsplit,urlunsplit
from bs4 import BeautifulSoup
from psycopg.types.json import Jsonb
from . import acquisition,arxiv_monitor,history,monitor_store as ms,store
from .paper_dedup import normalize_arxiv

VERSION='whitelist-source-history-1'
ARTICLE=re.compile(r'(?:research|publications?|papers?|blogs?|news|stories|articles|projects?|insights)',re.I)
PAGING=re.compile(r'^(?:next(?:\s+page)?|older(?:\s+posts)?|more|load more|[»›→]|下一页|下一頁|更早)$',re.I)


def _url(value):
    if not isinstance(value,str) or len(value)>4096 or any(ord(c)<32 or ord(c)==127 for c in value):
        return None
    try:
        p=urlsplit(value)
        if p.scheme not in ('http','https') or not p.hostname or p.username or p.password or p.port not in (None,80,443):
            return None
    except ValueError:
        return None
    path=quote(p.path or '/',safe="/%:@!$&'()*+,;=-._~")
    query=quote(p.query,safe="%=&?/:;+@!$'()*,-._~[]")
    result=urlunsplit((p.scheme,p.netloc,path,query,''))
    return result if len(result)<=4096 else None


def author_scope(source,start,end):
    text=parse_qs(urlsplit(source['original_url']).query).get('query',[source['name']])[0]
    # Preserve the original configured name; no entity/affiliation is inferred.
    query=text if re.search(r'\bau:',text) else 'au:"'+text.replace('"','')+'"'
    return {'provider':'arxiv_api','query':query,'start_date':start,'end_date':end,
      'sort_by':'submittedDate','sort_order':'ascending','original_url':source['original_url'],
      'author_identity_verified':False,'query_scope_not_complete_person_inventory':True}


def page_inventory(source,response):
    """One real official HTML/XML feed page, retaining pagination and source links."""
    origin=urlsplit(source['original_url']);actual=urlsplit(response['url'])
    allowed={origin.hostname};bridges=list(source.get('verified_root_redirects') or [])
    for bridge in bridges:
        if (_url(bridge.get('original_url',''))==_url(source['original_url'])
            and re.fullmatch('[a-f0-9]{64}',bridge.get('raw_sha256',''))
            and bridge.get('raw_path') and bridge.get('fetched_at')):
            target=urlsplit(bridge.get('final_url',''))
            if target.scheme=='https' and target.hostname:allowed.add(target.hostname)
    root_redirect=None
    if actual.hostname not in allowed:
        original=_url(response.get('original_url',''));configured=_url(source['original_url'])
        if (original and configured and original.rstrip('/')==configured.rstrip('/') and actual.scheme=='https'
                and response.get('raw_sha256') and response.get('raw_path') and response.get('fetched_at')):
            root_redirect={key:response[key] for key in ('raw_sha256','raw_path','fetched_at')}
            root_redirect.update(original_url=response['original_url'],final_url=response['url'],
              basis='Native HTTPS redirect from the exact configured original source root; no entity/IP inference')
            allowed.add(actual.hostname)
        else:
            raise acquisition.AcquisitionError('Official-source redirect changed host without configured-root transport evidence',code='source_host_changed')
    raw=response['body'];soup=BeautifulSoup(raw,'html.parser')
    title=acquisition._title(soup)
    if re.search(r'access denied|captcha|just a moment|forbidden|access restricted',title,re.I):
        raise acquisition.AcquisitionError('Official-source page is a challenge, not an empty inventory',code='access_restricted')
    for node in soup(['script','style','noscript','nav','footer','header']):node.decompose()
    if len(soup.get_text(' ',strip=True))<60:
        raise acquisition.AcquisitionError('Official source has insufficient readable content; dynamic rendering may be required',code='source_body_unavailable')
    references={};frontier=set();records={};pagination=set();unsupported=[]
    main=soup.find('main') or soup.find('article') or soup
    links=acquisition._links(main,response['url'])
    for link in links:
        target=_url(link['url'])
        if not target:
            unsupported.append({'url':link['url'],'locator':link.get('locator',{}),'reason':'unsupported_or_control_character_URI'})
            continue
        parts=urlsplit(target);identifier=normalize_arxiv(target)
        quote=link.get('context') or link.get('text') or target
        proof={k:response[k] for k in ('raw_sha256','raw_path','fetched_at')}
        proof.update(source_url=response['url'],target_url=target,quote=quote,locator=link.get('locator',{}),
          source_id=source['source_id'],claim_boundary='Official source links this target; no company IP/authorship inference')
        if identifier:
            references[identifier]={'arxiv_id':identifier,'evidence':proof}
            continue
        same=parts.hostname in allowed
        paging=same and (bool(PAGING.fullmatch(link.get('text','').strip())) or bool(re.search(r'[?&](?:page|offset|cursor|start)=',target)))
        research=same and ARTICLE.search(parts.path) and target.rstrip('/')!=source['original_url'].rstrip('/')
        if paging:
            frontier.add(target);pagination.add(target)
        elif research and not re.search(r'\.(?:png|jpe?g|gif|svg|ico|css|js|zip|gz|mp4|webm)$',parts.path,re.I):
            if not parts.path.lower().endswith('.pdf'):frontier.add(target)
            label=link.get('text','').strip()
            if len(label)>=8 and not PAGING.fullmatch(label):
                records[target]={'url':target,'kind':'official_page','title':label,
                  'metadata':{'source_id':source['source_id'],'metadata_source':VERSION,'source_url':response['url'],
                    'source_version':'sha256:'+response['raw_sha256'],'raw_sha256':response['raw_sha256'],'raw_path':response['raw_path'],
                    'last_synced_at':response['fetched_at'],'publication_status':'official_source_link_pending_content_review',
                    'first_submitted_at':None,'publication_date':None,'content_status':'metadata_only',
                    'fulltext_analyzed':False,'link_evidence':proof,'metadata_locator':proof['locator']}}
        elif parts.hostname in ('github.com','huggingface.co','modelscope.cn'):
            if re.fullmatch(r'/[\w.-]+/[\w.-]+/?',parts.path) and parts.path.strip('/').split('/')[0] not in ('orgs','organizations','settings','search','login','collections','spaces'):
                records[target]={'url':target,'kind':'repository' if parts.hostname=='github.com' else 'model_or_dataset',
                  'title':link.get('text') or target,'metadata':{'source_id':source['source_id'],'source_url':response['url'],
                    'metadata_source':VERSION,'link_evidence':proof,'official_status':'source_link_pending_review'}}
    return {'candidates':list(records.values()),'arxiv_references':list(references.values()),
      'frontier':sorted(frontier),'coverage':{'provider':'official_publications','endpoint':response['url'],
      'raw_sha256':response['raw_sha256'],'raw_path':response['raw_path'],'checked_at':response['fetched_at'],
      'page_link_count':len(links),'actual_pagination_links':sorted(pagination),'source_total':None,
      'whole_organization_history_verified':False,'model_filter_applied':False,'page_cap_applied':False,
      'verified_root_redirect':root_redirect,'unsupported_source_links':unsupported,**acquisition.response_provenance(response)}}


def _source(identifier):
    row=store.one("SELECT id,config FROM source_registry WHERE id=%s AND config->>'owner_agent'='research-technology'",(identifier,))
    if not row:raise ValueError('The original research-whitelist source is required')
    return dict(row['config'],source_id=row['id'])


def _job(conn,task,source):
    conn.execute('''INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role)
      VALUES(%s,'backfill','pipeline_managed','source_history_inventory',%s,%s,'pipeline_reference') ON CONFLICT DO NOTHING''',
      (task['id'],Jsonb({'provider':'official_inventory','source_id':source['source_id'],'inventory_scope':task['payload'].get('scope')}),
       Jsonb({'whole_task_item_limit':None,'metadata_before_deep_selection':True})))


def process(task):
    source=_source(task['payload']['registry_source_id'])
    live_queue=store.one('SELECT state,cursor FROM pipeline_queue WHERE id=%s',(task['id'],))
    if not live_queue or live_queue['state'] in ('paused','cancelled','canceled'):return
    if task['kind']=='official_inventory_fetch':
        found=arxiv_monitor.discover({'provider':'arxiv_api','ids':[task['payload']['arxiv_id']]},limit=100)
        if not found['candidates']:raise acquisition.AcquisitionError('Officially linked arXiv ID was absent',code='official_paper_metadata_missing')
        with store.connection() as conn:
            _job(conn,task,source)
            history.enqueue(conn,'normalization','metadata_page','source-paper-metadata:'+task['id']+':'+found['coverage']['raw_sha256'],
              {'job_id':task['id'],'candidates':found['candidates'],'coverage':dict(found['coverage'],official_link_evidence=task['payload']['evidence']),
               'priority':'bulk_bootstrap'})
            conn.execute("UPDATE pipeline_queue SET state='completed',cursor=%s,error=NULL,claimed_by=NULL,completed_at=now() WHERE id=%s",(Jsonb(found['cursor']),task['id']))
        return found
    inventory=store.one('SELECT * FROM source_history_inventories WHERE task_id=%s',(task['id'],))
    if not inventory:raise ValueError('Durable frozen source inventory missing')
    cursor=dict(task.get('cursor') or {});scope=inventory['scope']
    if inventory['pagination_complete']:
        history.task_update(task,'completed' if inventory['provider'] in ('arxiv_author_query','apple_publication_catalog','deepmind_publication_catalog') else 'completed_with_gaps')
        return
    if inventory['provider']=='apple_publication_catalog':
        from .apple_publication_catalog import parse
        response=acquisition.fetch(scope['url'],20_000_000)
        found=parse(response,str(inventory['target_start']),str(inventory['target_end']))
        ids=found['source_ids'];total=found['coverage']['source_total'];unparsed=[];references=[]
        next_cursor=found['cursor'];exhausted=found['exhausted'];coverage=found['coverage']
    elif inventory['provider']=='deepmind_publication_catalog':
        from . import deepmind_publication_catalog as catalog
        response=catalog.acquire(scope,cursor)
        found=catalog.parse(response,str(inventory['target_start']),str(inventory['target_end']),cursor)
        ids=found['source_ids'];total=found['coverage']['source_total'];unparsed=[];references=[]
        next_cursor=found['cursor'];exhausted=found['exhausted'];coverage=found['coverage']
    elif inventory['provider']=='arxiv_author_query':
        found=arxiv_monitor.discover(scope,cursor,limit=1000)
        ids=[c['metadata']['canonical_arxiv_id'] for c in found['candidates']]
        total=found['coverage'].get('total_reported')
        if isinstance(total,bool) or not isinstance(total,int) or total<0:
            raise acquisition.AcquisitionError('Author query has no trustworthy source total',code='source_denominator_missing')
        if total>30000 or found['coverage'].get('needs_partition'):
            raise acquisition.AcquisitionError('Author query exceeds official search window; retain scope for date partitioning',code='author_query_requires_date_partition')
        if inventory['source_total'] is not None and total!=inventory['source_total']:
            with store.connection() as conn:
                live=conn.execute('SELECT generation FROM source_history_inventories WHERE id=%s FOR UPDATE',(inventory['id'],)).fetchone()
                q=conn.execute('SELECT state,cursor FROM pipeline_queue WHERE id=%s FOR UPDATE',(task['id'],)).fetchone()
                if q['state'] in ('paused','cancelled','canceled'):return
                if q['cursor']!=cursor or live['generation']!=inventory['generation']:
                    raise ValueError('Source reference changed concurrently; incoming response retained by transport only')
                conn.execute('''INSERT INTO source_history_pages(id,inventory_id,generation,page_key,request_cursor,next_cursor,
                  source_ids,source_total,raw_sha256,raw_path,source_url,coverage,exhausted,parse_failures)
                  VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                  (store.identifier(),inventory['id'],inventory['generation'],ms.digest([cursor,found['coverage']['raw_sha256']]),
                   Jsonb(cursor),Jsonb(found['cursor']),Jsonb(ids),total,found['coverage']['raw_sha256'],found['coverage']['raw_path'],
                   found['coverage']['endpoint'],Jsonb(found['coverage']),bool(found['exhausted']),Jsonb(found['coverage'].get('unparsed_entries') or [])))
                conn.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'historical','source_inventory_reference_changed','retry_wait',%s)",
                  (task['id'],Jsonb(json.loads(json.dumps({'prior_reference':inventory,'incoming_total':total,'all_prior_pages_retained':True},default=str)))))
                _job(conn,task,source)
                if found['candidates']:
                    history.enqueue(conn,'normalization','metadata_page','source-history-changed:'+task['id']+':'+found['coverage']['raw_sha256'],
                      {'job_id':task['id'],'candidates':found['candidates'],'coverage':dict(found['coverage'],source_reference_changed=True,
                       source_inventory_id=inventory['id'],source_id=source['source_id']),'priority':'bulk_bootstrap'})
                conn.execute("UPDATE source_history_inventories SET generation=generation+1,source_total=NULL,source_ids='[]',source_evidence='[]',parse_failures=0,pagination_complete=false,state='source_changed',updated_at=now() WHERE id=%s AND generation=%s",
                  (inventory['id'],inventory['generation']))
                conn.execute("UPDATE pipeline_queue SET state='retry_wait',cursor='{}',claimed_by=NULL,next_run_at=now()+interval '1 hour',error=%s WHERE id=%s AND state NOT IN ('paused','cancelled','canceled')",
                  (Jsonb({'code':'source_total_changed','prior_pages_retained':True,'new_total':total}),task['id']))
            return {'state':'source_changed','source_total':None}
        unparsed=found['coverage'].get('unparsed_entries') or []
        next_cursor=found['cursor'];references=[];exhausted=found['exhausted'];coverage=found['coverage']
    else:
        frontier=list(cursor.get('frontier') or [source['original_url']]);visited=list(cursor.get('visited') or [])
        original_request=frontier.pop(0);url=_url(original_request)
        if not url:raise acquisition.AcquisitionError('Stored source frontier URI is unsupported; original value retained',code='unsupported_source_frontier_uri')
        page_source=dict(source,verified_root_redirects=cursor.get('verified_root_redirects') or [])
        try:
            response=acquisition.fetch(url,12_000_000)
        except acquisition.AcquisitionError as error:
            if error.code in ('http_404','http_410') and cursor.get('visited') and url.rstrip('/')!=_url(source['original_url']).rstrip('/'):
                from .source_history_failures import commit
                return commit(task,source,inventory,cursor,original_request,url,frontier,error)
            raise
        found=page_inventory(page_source,response)
        visited=list(dict.fromkeys(visited+[url]));frontier=list(dict.fromkeys(frontier+[v for v in found['frontier'] if v not in visited]))
        bridges=list(cursor.get('verified_root_redirects') or [])
        if found['coverage'].get('verified_root_redirect') and found['coverage']['verified_root_redirect'] not in bridges:
            bridges.append(found['coverage']['verified_root_redirect'])
        corrections=list(cursor.get('uri_encoding_corrections') or [])
        if original_request!=url:corrections.append({'original_url':original_request,'encoded_url':url})
        next_cursor=dict(cursor,frontier=frontier,visited=visited,verified_root_redirects=bridges,uri_encoding_corrections=corrections);ids=[c['url'] for c in found['candidates']]+['arxiv:'+r['arxiv_id'] for r in found['arxiv_references']]
        total=None;unparsed=[];references=found['arxiv_references'];exhausted=not frontier;coverage=found['coverage']
    expected=sorted(set(inventory['source_ids'])|set(ids));failures=inventory['parse_failures']+len(unparsed)
    if next_cursor==cursor and not exhausted:
        raise acquisition.AcquisitionError('Source pagination cursor did not advance',code='nonadvancing_source_cursor')
    complete=bool(exhausted and not failures and (total is None or len(expected)==total))
    terminal_gap=bool(exhausted and not complete)
    key=ms.digest([cursor,coverage['raw_sha256']]);state=('official_catalog_enumerated' if inventory['provider'] in ('apple_publication_catalog','deepmind_publication_catalog') else 'source_query_enumerated_identity_unverified' if total is not None else 'frontier_enumerated_organization_unverifiable') if complete else 'source_reference_incomplete' if terminal_gap else 'enumerating'
    with store.connection() as conn:
        live=conn.execute('SELECT * FROM source_history_inventories WHERE id=%s FOR UPDATE',(inventory['id'],)).fetchone()
        q=conn.execute('SELECT state,cursor FROM pipeline_queue WHERE id=%s FOR UPDATE',(task['id'],)).fetchone()
        if q['state'] in ('paused','cancelled','canceled'):return
        if q['cursor']!=cursor or live['generation']!=inventory['generation']:
            raise ValueError('Source inventory cursor/generation advanced concurrently; original task preserved')
        prior_kinds=[]
        if inventory['provider'] in ('apple_publication_catalog','deepmind_publication_catalog'):
            prior_kinds=conn.execute('''SELECT id,candidate_key,canonical_url,kind,current_metadata_version
              FROM research_candidates WHERE canonical_url=ANY(%s) AND kind IN ('official_page','research_output')
              ORDER BY candidate_key FOR UPDATE''',([c['url'] for c in found['candidates']],)).fetchall()
            # Preserve the old derived type in the immutable source page before
            # promoting an exact URL explicitly typed paper by the publisher.
            coverage=dict(coverage,prior_candidate_classifications=prior_kinds,
              candidate_kind_change_basis='Exact URL explicitly listed as paper in authenticated official catalog; original versions untouched')
        inserted=conn.execute('''INSERT INTO source_history_pages(id,inventory_id,generation,page_key,request_cursor,next_cursor,
          source_ids,source_total,raw_sha256,raw_path,source_url,coverage,exhausted,parse_failures)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id''',
          (store.identifier(),inventory['id'],inventory['generation'],key,Jsonb(cursor),Jsonb(next_cursor),Jsonb(ids),total,coverage['raw_sha256'],
           coverage['raw_path'],coverage['endpoint'],Jsonb(coverage),bool(exhausted),Jsonb(unparsed))).fetchone()
        if inserted:
            _job(conn,task,source)
            if prior_kinds:
                conn.execute("UPDATE research_candidates SET kind='paper' WHERE id=ANY(%s)",([c['id'] for c in prior_kinds],))
            if found['candidates']:
                history.enqueue(conn,'normalization','metadata_page','source-history:'+inserted['id'],
                  {'job_id':task['id'],'candidates':found['candidates'],'coverage':dict(coverage,source_inventory_id=inventory['id'],source_id=source['source_id']),
                   'priority':'bulk_bootstrap'})
            for ref in references:
                history.enqueue(conn,'historical','official_inventory_fetch','source-history-paper:'+ms.digest([source['source_id'],ref['arxiv_id']]),
                  {'registry_source_id':source['source_id'],'arxiv_id':ref['arxiv_id'],'evidence':ref['evidence'],'priority':'user_requested'})
            evidence=list(live['source_evidence'])+[{'source_url':coverage['endpoint'],'raw_sha256':coverage['raw_sha256'],
              'raw_path':coverage['raw_path'],'checked_at':coverage.get('checked_at')}]
            conn.execute('''UPDATE source_history_inventories SET state=%s,source_total=%s,source_ids=%s,
              pagination_complete=%s,parse_failures=%s,source_evidence=%s,updated_at=now(),
              completed_at=CASE WHEN %s THEN now() ELSE NULL END WHERE id=%s''',
              (state,total,Jsonb(expected),complete,failures,Jsonb(evidence),complete,inventory['id']))
        queue_state=('completed' if total is not None else 'completed_with_gaps') if complete else 'needs_review' if terminal_gap else 'queued'
        error={'code':'source_reference_incomplete','source_total':total,'source_unique_ids':len(expected),'parse_failures':failures} if terminal_gap else None
        conn.execute('''UPDATE pipeline_queue SET state=%s,cursor=%s,error=%s,claimed_by=NULL,
          next_run_at=now(),completed_at=CASE WHEN %s THEN now() ELSE NULL END WHERE id=%s''',
          (queue_state,Jsonb(next_cursor),Jsonb(error) if error else None,complete,task['id']))
        conn.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'historical','whitelist_source_history_page',%s,%s)",
          (task['id'],state,Jsonb({'inventory_id':inventory['id'],'source_id':source['source_id'],'source_total':total,
            'source_unique_ids':len(expected),'page_metadata_records':len(found['candidates']),'pagination_complete':complete,
            'identity_verified':False,'whole_person_or_organization_complete':False,'coverage':coverage})))
    return {'state':state,'source_total':total,'source_unique_ids':len(expected),'pagination_complete':complete}


def seed(start=history.START,end=history.END):
    date.fromisoformat(start);date.fromisoformat(end)
    if start>end:raise ValueError('Date scope reversed')
    sources=store.rows("SELECT id,config FROM source_registry WHERE config->>'owner_agent'='research-technology' AND config->>'priority' IN ('P0','P1') ORDER BY id")
    result=[]
    with store.connection() as conn:
        for row in sources:
            source=dict(row['config'],source_id=row['id']);author=source['category'].startswith('09')
            provider='arxiv_author_query' if author else 'official_link_frontier'
            scope=author_scope(source,start,end) if author else {'provider':'official_publications','url':source['original_url'],
              'target_start':start,'target_end':end,'no_page_cap':True,'whole_organization_denominator_available':False}
            identity=VERSION+':'+ms.digest([source['source_id'],start,end,scope])
            task=history.enqueue(conn,'historical','official_inventory',identity,{'registry_source_id':source['source_id'],
              'scope':scope,'priority':'user_requested','target_start':start,'target_end':end})
            inv=conn.execute('''INSERT INTO source_history_inventories(id,identity_key,source_id,task_id,provider,target_start,target_end,scope)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(identity_key) DO NOTHING RETURNING id''',
              (store.identifier(),identity,source['source_id'],task,provider,start,end,Jsonb(scope))).fetchone()
            result.append({'source_id':source['source_id'],'name':source['name'],'task_id':task,'provider':provider,'new_inventory':bool(inv)})
    return result
