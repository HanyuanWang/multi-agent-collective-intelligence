"""Versioned public HTML body proof from already retained native READ bytes.

No HTTP, browser, CSS/JS execution, quota use, old parser or article mutation.
A proof authenticates a selected static public DOM body and exact text location;
it does not authenticate the author's claims or certify an entire WeChat article.
"""
from __future__ import annotations
import copy,json,re
from collections import OrderedDict
from datetime import datetime,timezone
from pathlib import Path
from threading import RLock
from urllib.parse import urlsplit
import bs4
from bs4 import BeautifulSoup,Comment,NavigableString,Tag
import wi_db as db
import wi_quantitative_transport as native
VERSION='quantitative-public-html-body-parser-1.0'
METHOD='runtime_http_html'
MODE='DERIVED_PUBLIC_HTML_BODY'
MAX_BYTES=12*1024*1024
MAX_NODES=200000
MAX_TEXT=4000000
_CACHE=OrderedDict();_LOCK=RLock()
_BLOCKS={'h1','h2','h3','h4','h5','h6','p','li','blockquote','pre','td','th','section','div','figcaption','article','main','address','dt','dd'}
_EXCLUDE={'script','style','template','noscript','nav','footer','aside','form','button','input','select','textarea','option','iframe','object','embed','svg','canvas','head'}
_CHROME=re.compile(r'(?:^|[-_])(?:nav|navigation|navbar|menu|breadcrumb|related|recommend|recommendation|share|advertisement|advertising|cookie-banner|paywall|subscribe-gate)(?:$|[-_])',re.I)
_HIDDEN_CLASS=re.compile(r'^(?:hidden|hide|sr-only|visually-hidden|d-none|screen-reader-only)(?:$|[-_])',re.I)
_HIDE_CSS=re.compile(r'(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse)|content-visibility\s*:\s*hidden|opacity\s*:\s*0(?:\.0*)?(?![.\d])|font-size\s*:\s*0(?:px|em|rem|pt|%)?(?![.\d]))\s*(?:!important)?\s*(?:;|$)',re.I)
_GATE=re.compile(r'环境异常|请完成验证|完成验证后|verify you are human|enable javascript and cookies|登录后阅读全文|付费后阅读全文|订阅后阅读全文|read the full article by subscribing|sign in to (?:continue|read)|subscribe to (?:continue reading|read (?:the )?full)|access denied',re.I)
_TRUNCATED=re.compile(r'展开剩余全文|内容加载失败|正文加载中|remaining (?:article|content) is (?:locked|restricted)',re.I)

def _time(value):
    t=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    if t.tzinfo is None:raise ValueError('HTML provenance time must be timezone-aware')
    return t

def _dom_path(node):
    if isinstance(node,NavigableString):
        siblings=[x for x in node.parent.children if isinstance(x,NavigableString) and not isinstance(x,Comment)]
        index=next(i for i,x in enumerate(siblings,1) if x is node)
        return _dom_path(node.parent)+'/text()['+str(index)+']'
    parts=[]
    while isinstance(node,Tag) and node.name!='[document]':
        siblings=[x for x in node.parent.children if isinstance(x,Tag) and x.name==node.name] if node.parent else [node]
        index=next(i for i,x in enumerate(siblings,1) if x is node)
        parts.append(node.name+'['+str(index)+']');node=node.parent
    return '/'+ '/'.join(reversed(parts))

def _hidden_css_nodes(soup):
    """Apply only exclusion rules. Never fetch styles, reveal content or run JS."""
    hidden=set()
    for style in soup.find_all('style'):
        css=re.sub(r'/\*.*?\*/','',style.get_text(),flags=re.S)
        for selectors,declarations in re.findall(r'([^{}]+)\{([^{}]*)\}',css):
            if not _HIDE_CSS.search(declarations):continue
            # Unsupported concealment selectors must fail closed, not expose text.
            if selectors.lstrip().startswith('@'):raise ValueError('Unsupported CSS concealment rule')
            try:nodes=soup.select(selectors.strip())
            except Exception as exc:raise ValueError('Unsupported CSS concealment selector') from exc
            hidden.update(id(x) for x in nodes)
    return hidden

def _excluded(node,css_hidden):
    for tag in [node,*node.parents]:
        if not isinstance(tag,Tag):continue
        if tag.name in _EXCLUDE or id(tag) in css_hidden:return True
        if tag.has_attr('hidden') or tag.has_attr('inert') or str(tag.get('aria-hidden','')).lower() in ('true','1'):return True
        if _HIDE_CSS.search(str(tag.get('style',''))):return True
        if str(tag.get('role','')).lower() in ('navigation','menu','menubar','banner','complementary'):return True
        names=[str(tag.get('id','')),*[str(x) for x in tag.get('class',[])]]
        if any(_CHROME.search(n) or _HIDDEN_CLASS.search(n) for n in names):return True
        if tag.name=='dialog' and not tag.has_attr('open'):return True
        if tag.name=='details' and not tag.has_attr('open'):
            if node is tag:continue  # Traverse the container to keep only its public summary.
            summary=tag.find('summary',recursive=False)
            if summary is None or not (node is summary or any(p is summary for p in node.parents)):return True
    return False

def _json_objects(value):
    if isinstance(value,dict):
        yield value
        for v in value.values():yield from _json_objects(v)
    elif isinstance(value,list):
        for v in value:yield from _json_objects(v)

def _restricted(soup,url,css_hidden,body_text):
    # A retained HTTP200 is not permission to extract a locked or challenged body.
    visible=' '.join(str(n).strip() for n in soup.descendants if isinstance(n,NavigableString) and not isinstance(n,Comment) and not _excluded(n.parent,css_hidden))
    if _GATE.search(visible) or _TRUNCATED.search(body_text):raise ValueError('Access challenge, authorization gate or truncated body; remains paused')
    if native.acquisition.script_access_challenge(str(soup)):raise ValueError('Access challenge script; remains paused')
    category=native.acquisition.failure_category(visible,http_status=200,response_url=url,body_found=True)
    if category in ('PAGE_DELETED','AUTH_REQUIRED','AUTHORIZATION_REQUIRED','ACCESS_RESTRICTED') and len(body_text)<500:raise ValueError('Restricted or deleted public page: '+category)
    if soup.select_one('[itemprop="isAccessibleForFree"][content="false"], [data-paywall="true"], [data-paywall="1"], .paywall, #paywall, .paywall-content, .subscription-required, .login-required, [data-access-restricted="true"]'):raise ValueError('Public HTML declares authorization or payment required')
    for form in soup.find_all(['form','iframe']):
        target=str(form.get('action') or form.get('src') or '')
        if re.search(r'(?:^|[/?.&=_-])(?:captcha|challenge|verify-human)(?:$|[/?.&=_-])',target,re.I):raise ValueError('Access challenge form/frame; remains paused')
    for tag in soup.find_all('script',type='application/ld+json'):
        try:objects=_json_objects(json.loads(tag.string or tag.get_text()))
        except (ValueError,TypeError):continue
        for obj in objects:
            kind=obj.get('@type',[]);kind=[kind] if isinstance(kind,str) else kind
            if not isinstance(kind,list):continue
            if set(kind)&{'CollectionPage','SearchResultsPage'}:raise ValueError('Collection/search page is not a single article body')
            if set(kind)&{'Article','NewsArticle','BlogPosting','ScholarlyArticle','Report'} and obj.get('isAccessibleForFree') in (False,'false','False'):raise ValueError('Article metadata declares paid or authorized-only content')

def _select_body(soup,url,css_hidden):
    if native.acquisition.is_directory_url(url):raise ValueError('Directory URL is not a single public article body')
    selectors=['[itemprop="articleBody"]','article','.article-content, .article_content, .post-content, .entry-content, #articleContent, #article-content, .news-content, .content-article, .rich_media_content, .article-body, .article-detail-content, .news-detail-content']
    host=(urlsplit(url).hostname or '').lower()
    if host in ('www.thepaper.cn','m.thepaper.cn','thepaper.cn') and re.fullmatch(r'/newsDetail_forward_\d+',urlsplit(url).path):
        selectors.insert(0,'div[class^="cententWrap__"], div[class^="contentWrap__"]')
    selectors.append('main, [role="main"]')
    for selector in selectors:
        candidates=[x for x in soup.select(selector) if not _excluded(x,css_hidden)]
        # Nested aliases for one body are not separate articles. Keep outer root.
        ids={id(x) for x in candidates}
        candidates=[x for x in candidates if not any(id(p) in ids for p in x.parents)]
        if not candidates:continue
        if len(candidates)!=1:raise ValueError('Ambiguous multiple public article bodies; no longest-body guessing')
        return candidates[0],selector
    raise ValueError('No visible identifiable public article body')

def _normalize_group(nodes):
    chars=[];owners=[]
    for i,node in enumerate(nodes):
        for char in str(node):
            if char.isspace():
                if chars and chars[-1]!=' ':chars.append(' ');owners.append(i)
            else:chars.append(char);owners.append(i)
    if chars and chars[-1]==' ':chars.pop();owners.pop()
    return ''.join(chars),owners

def _parse_html_body(body,url,title):
    if not isinstance(body,bytes) or not 0<len(body)<=MAX_BYTES:raise ValueError('HTML body exceeds complete bounded parsing limit; never truncate')
    if body.lstrip().startswith(b'%PDF-'):raise ValueError('Actual body is not public HTML')
    soup=BeautifulSoup(body,'html.parser')
    if '\ufffd' in soup.get_text():raise ValueError('Invalid replacement characters in HTML decoding; cannot certify exact text')
    if sum(1 for _ in soup.descendants)>MAX_NODES:raise ValueError('HTML DOM exceeds complete bounded node limit; never truncate')
    css_hidden=_hidden_css_nodes(soup);root,selector=_select_body(soup,url,css_hidden)
    # Build original DOM paths once; wide articles must not cost O(nodes squared).
    paths={id(root):_dom_path(root)};stack=[root]
    while stack:
        parent=stack.pop();counts={};text_index=0
        for child in parent.children:
            if isinstance(child,Comment):continue
            if isinstance(child,Tag):
                counts[child.name]=counts.get(child.name,0)+1
                paths[id(child)]=paths[id(parent)]+'/'+child.name+'['+str(counts[child.name])+']';stack.append(child)
            elif isinstance(child,NavigableString):
                text_index+=1;paths[id(child)]=paths[id(parent)]+'/text()['+str(text_index)+']'
    groups=[];owner=None;nodes=[]
    def flush():
        nonlocal owner,nodes
        if nodes:
            text,positions=_normalize_group(nodes)
            if text:groups.append((owner,list(nodes),text,positions))
        owner=None;nodes=[]
    def visit(tag):
        nonlocal owner,nodes
        if isinstance(tag,Comment):return
        if isinstance(tag,NavigableString):
            block=next((p for p in tag.parents if p is root or p.name in _BLOCKS),root)
            if owner is not block:flush();owner=block
            nodes.append(tag);return
        if not isinstance(tag,Tag) or _excluded(tag,css_hidden):return
        if tag.name in ('br','hr'):flush();return
        for child in tag.children:visit(child)
    visit(root);flush()
    segments=[];lines=[];offset=0
    for i,(block,raw_nodes,text,positions) in enumerate(groups):
        node_ranges=[];bounds={}
        for j,k in enumerate(positions):
            if k not in bounds:bounds[k]=[j,j+1]
            else:bounds[k][1]=j+1
        for ni,n in enumerate(raw_nodes):
            if ni not in bounds:continue
            a,b=bounds[ni]
            node_ranges.append({'dom_path':paths[id(n)],'raw_node_sha256':native.sha(str(n)),'normalized_text':text[a:b],'text_start':offset+a,'text_end':offset+b})
        segments.append({'segment_index':i,'segment_id':'s'+str(i),'block_dom_path':paths[id(block)],'text':text,'text_sha256':native.sha(text),'text_start':offset,'text_end':offset+len(text),'nodes':node_ranges})
        lines.append(text);offset+=len(text)+1
        if offset>MAX_TEXT:raise ValueError('HTML text exceeds complete bounded text limit; never truncate')
    full='\n'.join(lines)+ ('\n' if lines else '')
    if not full.strip():raise ValueError('Selected public HTML body has no visible text')
    _restricted(soup,url,css_hidden,full)
    selected=str(root)
    return {'url':url,'title':title or (soup.title.get_text(' ',strip=True) if soup.title else ''),'parser_version':VERSION,'engine':'BeautifulSoup/html.parser','engine_version':bs4.__version__,'body_sha256':native.sha(body),'body_selector':selector,'body_dom_path':paths[id(root)],'selected_body_html':selected,'selected_body_html_sha256':native.sha(selected),'text':full,'text_sha256':native.sha(full),'segments':segments,'segment_count':len(segments),'all_selected_visible_text_nodes_included':True,'normalization':'HTML entities decoded by html.parser; literal adjacent inline text concatenated; whitespace collapsed to one space per block run; br/block boundary newline. Original bytes and node SHA retained.','visibility_scope':'Static public DOM only; excludes hidden/inert/aria-hidden, inline and embedded concealment CSS, closed details/dialog, scripts/templates/forms/navigation. External CSS is not fetched; JS never executed.','full_article_verified':False,'fact_verified':False,'independently_verified':False,'network_requests':0}

def parse_html_body(body,url,title=''):
    key=(native.sha(body),url,title,VERSION,bs4.__version__)
    with _LOCK:
        if key in _CACHE:_CACHE.move_to_end(key);return copy.deepcopy(_CACHE[key])
    doc=_parse_html_body(body,url,title)
    with _LOCK:
        _CACHE[key]=copy.deepcopy(doc)
        while len(_CACHE)>4:_CACHE.popitem(last=False)
    return doc

def _parent(receipt_id,conn):
    row=conn.execute('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(receipt_id,)).fetchone()
    if not row or row['state']!='READ' or row['http_status']!=200 or row['capture_method']!=native.CAPTURE_METHOD or row['parser_version']!=native.PARSER_VERSION:raise ValueError('HTML parent requires a completed native READ/200 receipt')
    task=conn.execute('SELECT * FROM qv_source_tasks WHERE task_id=%s',(row['task_id'],)).fetchone()
    if not task or task['run_id']!=row['run_id'] or task['url']!=row['requested_url'] or not row['final_url']:raise ValueError('HTML parent task URL/run binding mismatch')
    if str(row['response_type']).split(';',1)[0].strip().lower() not in ('text/html','application/xhtml+xml'):raise ValueError('HTML proof requires an actual captured HTML response')
    path=native._inside(row['envelope_path']);envelope=json.loads(path.read_text('utf-8'))
    original={'url':row['final_url'],'title':envelope['document'].get('title',''),'publisher':'','source_type':'UNCLASSIFIED','method':'runtime_http' if row['capture_mode']=='NEW_HTTP' else 'runtime_http_archive','capture_mode':row['capture_mode'],'receipt_id':row['receipt_id'],'fetched_at':str(row['started_at'] if row['capture_mode']=='NEW_HTTP' else row['original_observed_at']),'access_status':'READ','http_status':200,'raw_path':row['envelope_path'],'raw_sha256':row['envelope_sha256'],'text':envelope['document']['text']}
    native.validate_native_source(original,{'quote':original['text']},conn)
    body_path=Path(row.get('body_path') or '').resolve()
    if not body_path.is_file():raise ValueError('HTML parent actual captured body is missing')
    body=body_path.read_bytes()
    if native.sha(body)!=row['body_sha256']:raise ValueError('HTML parent actual body SHA mismatch')
    parent={'receipt_id':receipt_id,'state':'READ','http_status':200,'capture_mode':row['capture_mode'],'requested_url':row['requested_url'],'final_url':row['final_url'],'response_type':row['response_type'],'fetched_at':original['fetched_at'],'body_path':str(body_path),'body_sha256':row['body_sha256'],'envelope_path':str(path),'envelope_sha256':row['envelope_sha256'],'original_parser_version':row['parser_version'],'original_text_sha256':row['parsed_text_sha256'],'request_sent':row['request_sent']}
    return row,parent,body,original['title']

def create_html_proof(parent_receipt_id,conn=None):
    if conn is None:
        with db.connection() as c:return create_html_proof(parent_receipt_id,c)
    row,parent,body,title=_parent(parent_receipt_id,conn)
    pid=native.sha(native.json_text([db.SCHEMA,VERSION,parent_receipt_id,parent['body_sha256']]))[:32]
    conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',(db.SCHEMA+':html-body:'+pid,))
    old=conn.execute('SELECT * FROM qv_html_body_proofs WHERE proof_id=%s',(pid,)).fetchone()
    if old:
        validate_html_document(source_for_packet(pid,conn=conn),conn)
        return {'proof_id':pid,'parent_receipt_id':parent_receipt_id,'capture_mode':MODE,'network_requests':0,'fact_verified':False,'full_article_verified':False,'idempotent_replay':True}
    doc=parse_html_body(body,parent['final_url'],title);created=datetime.now(timezone.utc).isoformat()
    envelope={'schema':VERSION,'database_schema':db.SCHEMA,'proof_id':pid,'parent':parent,'capture_mode':MODE,'request_sent':False,'network_requests':0,'derived_at':created,'document':doc}
    out=native.RAW_ROOT/row['run_id']/'html-body'/pid/'html-body-envelope.json'
    raw=native.json_text(envelope).encode('utf-8');native._write_new(out,raw)
    conn.execute('''INSERT INTO qv_html_body_proofs(proof_id,parent_receipt_id,parser_version,capture_mode,source_url,parent_capture_mode,parent_observed_at,parent_body_sha256,parent_envelope_sha256,body_dom_path,selected_body_html_sha256,segment_count,body_text_sha256,envelope_path,envelope_sha256,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(pid,parent_receipt_id,VERSION,MODE,parent['final_url'],parent['capture_mode'],parent['fetched_at'],parent['body_sha256'],parent['envelope_sha256'],doc['body_dom_path'],doc['selected_body_html_sha256'],doc['segment_count'],doc['text_sha256'],str(out.resolve()),native.sha(raw),created))
    return {'proof_id':pid,'parent_receipt_id':parent_receipt_id,'capture_mode':MODE,'segments':doc['segment_count'],'text_characters':len(doc['text']),'body_text_sha256':doc['text_sha256'],'network_requests':0,'fact_verified':False,'full_article_verified':False,'idempotent_replay':False}

def source_for_packet(proof_id,source_type='UNCLASSIFIED',publisher='',conn=None):
    if conn is None:
        with db.connection() as c:return source_for_packet(proof_id,source_type,publisher,c)
    row=conn.execute('SELECT * FROM qv_html_body_proofs WHERE proof_id=%s',(proof_id,)).fetchone()
    if not row:raise ValueError('No durable app-owned derived HTML body proof')
    path=native._inside(row['envelope_path']);raw=path.read_bytes()
    if native.sha(raw)!=row['envelope_sha256']:raise ValueError('Derived HTML envelope SHA mismatch')
    envelope=json.loads(raw)
    return {'url':row['source_url'],'title':envelope['document']['title'],'publisher':publisher,'source_type':source_type,'method':METHOD,'capture_mode':MODE,'html_proof_id':proof_id,'parent_receipt_id':row['parent_receipt_id'],'fetched_at':str(row['parent_observed_at']),'access_status':'READ','http_status':200,'request_sent':False,'network_requests':0,'raw_path':str(path),'raw_sha256':row['envelope_sha256'],'text':envelope['document']['text'],'full_article_verified':False}

def _proof(source,conn):
    pid=source.get('html_proof_id')
    if pid:row=conn.execute('SELECT * FROM qv_html_body_proofs WHERE proof_id=%s',(pid,)).fetchone()
    else:
        rows=conn.execute('SELECT * FROM qv_html_body_proofs WHERE envelope_path=%s AND envelope_sha256=%s AND source_url=%s LIMIT 2',(str(native._inside(source.get('raw_path',''))),source.get('raw_sha256'),native.canonical(source.get('url','')))).fetchall()
        row=rows[0] if len(rows)==1 else None
    if not row:raise ValueError('HTML evidence requires a durable app-owned derived proof')
    return row

def _validated_document(source,conn):
    row=_proof(source,conn)
    if row['parser_version']!=VERSION or row['capture_mode']!=MODE or source.get('method')!=METHOD or source.get('capture_mode',MODE)!=MODE:raise ValueError('Derived HTML parser/method/mode mismatch')
    if source.get('parent_receipt_id',row['parent_receipt_id'])!=row['parent_receipt_id']:raise ValueError('Derived HTML parent receipt mismatch')
    if native.canonical(source.get('url',''))!=row['source_url']:raise ValueError('Derived HTML URL differs from actual captured source')
    if source.get('access_status')!='READ' or source.get('http_status')!=200 or source.get('request_sent',False) is not False or source.get('network_requests',0)!=0 or source.get('full_article_verified',False) is not False:raise ValueError('Derived HTML cannot claim a new request, false status or whole-article verification')
    if _time(source.get('fetched_at'))!=row['parent_observed_at']:raise ValueError('Derived HTML read date must preserve actual parent date')
    path=native._inside(source.get('raw_path',''));raw=path.read_bytes()
    if str(path)!=row['envelope_path'] or native.sha(raw)!=row['envelope_sha256'] or source.get('raw_sha256')!=row['envelope_sha256']:raise ValueError('Derived HTML envelope path/SHA does not match DB')
    envelope=json.loads(raw);original,parent,body,title=_parent(row['parent_receipt_id'],conn)
    expected_id=native.sha(native.json_text([db.SCHEMA,VERSION,row['parent_receipt_id'],parent['body_sha256']]))[:32]
    checks={'schema':VERSION,'database_schema':db.SCHEMA,'proof_id':expected_id,'parent':parent,'capture_mode':MODE,'request_sent':False,'network_requests':0}
    if row['proof_id']!=expected_id or any(envelope.get(k)!=v for k,v in checks.items()) or _time(envelope.get('derived_at'))!=row['created_at']:raise ValueError('Derived HTML envelope differs from durable parent provenance')
    if row['parent_body_sha256']!=parent['body_sha256'] or row['parent_envelope_sha256']!=parent['envelope_sha256'] or row['parent_capture_mode']!=parent['capture_mode'] or row['parent_observed_at']!=_time(parent['fetched_at']) or row['source_url']!=parent['final_url']:raise ValueError('Derived HTML DB parent binding mismatch')
    doc=parse_html_body(body,parent['final_url'],title)
    if doc!=envelope.get('document') or doc['text_sha256']!=row['body_text_sha256'] or doc['segment_count']!=row['segment_count'] or doc['body_dom_path']!=row['body_dom_path'] or doc['selected_body_html_sha256']!=row['selected_body_html_sha256']:raise ValueError('Derived HTML differs from complete recomputed original DOM body')
    if source.get('text')!=doc['text'] or source.get('title')!=doc['title']:raise ValueError('Derived HTML source text/title substitution rejected')
    return row,original,doc

def _expected_location(row,doc,index,start,end):
    if type(index) is not int or not 0<=index<len(doc['segments']):raise ValueError('HTML segment location invalid')
    segment=doc['segments'][index]
    if type(start) is not int or type(end) is not int or not segment['text_start']<=start<end<=segment['text_end']:raise ValueError('HTML character range outside original segment')
    ranges=[]
    for node in segment['nodes']:
        a=max(start,node['text_start']);b=min(end,node['text_end'])
        if a<b:ranges.append({'dom_path':node['dom_path'],'raw_node_sha256':node['raw_node_sha256'],'node_text_start':node['text_start'],'node_text_end':node['text_end'],'text_start':a,'text_end':b})
    if not ranges or ranges[0]['text_start']!=start or ranges[-1]['text_end']!=end:raise ValueError('HTML quote range lacks original visible DOM nodes')
    return {'html_proof_id':row['proof_id'],'segment_index':index,'segment_id':segment['segment_id'],'block_dom_path':segment['block_dom_path'],'segment_text_sha256':segment['text_sha256'],'selected_body_html_sha256':doc['selected_body_html_sha256'],'document_text_sha256':doc['text_sha256'],'text_start':start,'text_end':end,'dom_ranges':ranges}

def _location(row,doc,evidence):
    loc=evidence.get('location') or evidence.get('evidence_location')
    if not isinstance(loc,dict):raise ValueError('HTML quote requires explicit segment/DOM/character location')
    expected=_expected_location(row,doc,loc.get('segment_index'),loc.get('text_start'),loc.get('text_end'))
    if loc!=expected:raise ValueError('HTML quote location differs from exact original DOM coordinates/SHA')
    quote=evidence.get('quote')
    if not isinstance(quote,str) or not quote or quote!=doc['text'][loc['text_start']:loc['text_end']]:raise ValueError('HTML quote differs from exact original character range')
    return expected

def validate_html_document(source,conn=None):
    """Inventory only: does not admit a fact or an unlocated quote."""
    if conn is None:
        with db.connection() as c:return validate_html_document(source,c)
    row,parent,doc=_validated_document(source,conn)
    return {'method':METHOD,'html_proof_id':row['proof_id'],'parent_receipt_id':row['parent_receipt_id'],'capture_mode':MODE,'parent_capture_mode':parent['capture_mode'],'fetched_at':str(row['parent_observed_at']),'body_text_sha256':doc['text_sha256'],'segment_count':doc['segment_count'],'network_requests':0,'document_binding_validated':True,'quote_location_validated':False,'full_article_verified':False,'fact_verified':False,'independently_verified':False}

def validate_html_source(source,evidence,conn=None):
    if conn is None:
        with db.connection() as c:return validate_html_source(source,evidence,c)
    row,parent,doc=_validated_document(source,conn);loc=_location(row,doc,evidence)
    return {'method':METHOD,'html_proof_id':row['proof_id'],'parent_receipt_id':row['parent_receipt_id'],'capture_mode':MODE,'parent_capture_mode':parent['capture_mode'],'fetched_at':str(row['parent_observed_at']),'body_text_sha256':doc['text_sha256'],'segment_index':loc['segment_index'],'block_dom_path':loc['block_dom_path'],'text_start':loc['text_start'],'text_end':loc['text_end'],'network_requests':0,'document_binding_validated':True,'quote_location_validated':True,'full_article_verified':False,'fact_verified':False,'independently_verified':False}

def html_evidence(source,segment_index,*,quote=None,occurrence=0,relation='CONTEXT',reason,conn=None):
    """Make exact, verifiable original paragraph or substring coordinates."""
    if conn is None:
        with db.connection() as c:return html_evidence(source,segment_index,quote=quote,occurrence=occurrence,relation=relation,reason=reason,conn=c)
    row,parent,doc=_validated_document(source,conn)
    if type(segment_index) is not int or not 0<=segment_index<len(doc['segments']):raise ValueError('HTML segment location invalid')
    segment=doc['segments'][segment_index]
    if quote is None:quote=segment['text']
    if not isinstance(quote,str) or not quote or type(occurrence) is not int or occurrence<0:raise ValueError('Exact nonempty HTML quote and occurrence required')
    offsets=[m.start() for m in re.finditer('(?='+re.escape(quote)+')',segment['text'])]
    if occurrence>=len(offsets):raise ValueError('Requested quote is absent from selected original segment')
    start=segment['text_start']+offsets[occurrence];end=start+len(quote)
    loc=_expected_location(row,doc,segment_index,start,end)
    return {'source':source,'quote':quote,'relation':relation,'reason':reason,'location':loc}
