"""Official proceedings metadata, using mature XML/BibTeX/YAML parsers.

ACL authoritative XML is enumerated from its official untruncated Git tree.
Its official volume BibTeX exports are the independent website fallback; PMLR's
official volume manifest and citeproc/BibTeX exports are followed from real hrefs.
No PDF is downloaded, no Git clone or publisher script is run.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from calendar import month_abbr,month_name,monthrange
from datetime import date
from pathlib import Path
from .storage_paths import stored_path
from urllib.parse import urljoin,urlsplit
from xml.etree.ElementTree import Comment,TreeBuilder

import bibtexparser
from bibtexparser.customization import author as bib_author
from bibtexparser.latexenc import latex_to_unicode
from bs4 import BeautifulSoup
from defusedxml import ElementTree as SafeET
import yaml

from . import acquisition

ACL='https://aclanthology.org/'
PMLR='https://proceedings.mlr.press/'
PARSER_VERSION='proceedings-1.3'


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()


def _jsonable(value):
    return json.loads(json.dumps(value,ensure_ascii=False,default=str))


def _soup(raw):
    return BeautifulSoup(raw,'lxml')


def _text(node):
    return ''.join(node.itertext()).strip() if node is not None else None


def _date(year,month=None,day=None):
    try:
        year=int(str(year).strip())
    except (ValueError,TypeError):
        return None,'unknown'
    if not 1900<=year<=2200:
        return None,'unknown'
    if month:
        months={value.lower():index for index in range(1,13) for value in (month_name[index],month_abbr[index],str(index),str(index).zfill(2))}
        month=months.get(str(month).strip().lower())
    if not month:
        return str(year),'year'
    if day:
        try:
            return date(year,int(month),int(day)).isoformat(),'day'
        except (ValueError,TypeError):
            pass
    return f'{year:04d}-{int(month):02d}','month'


def _base(identifier,title,authors,abstract,url,publication,precision,venue,doi,source,**extra):
    return {'url':url,'kind':'paper','title':title,'metadata':{
        'source_identifier':identifier,'title':title,'authors':authors,'abstract':abstract,
        'publication_date':publication,'publication_date_precision':precision,
        'publication_date_basis':'publisher_bibliographic_date_not_arxiv_submission',
        'first_submitted_at':None,'version_at':None,'arxiv_id':None,
        'publication_status':'published_proceedings_official_record',
        'peer_review_status':'not_inferred_for_every_proceedings_item',
        'venue':venue,'journal_reference':venue,'doi':doi,'html_url':url,'pdf_url':None,
        'categories':[],'metadata_source':source['provider'],'source_url':source['url'],
        'last_synced_at':source.get('fetched_at'),'raw_sha256':source.get('raw_sha256'),
        'raw_path':source.get('raw_path'),'content_status':'metadata_only','fulltext_analyzed':False,
        'metadata_locator':{'type':'publisher_metadata','source_identifier':identifier},
        'author_identity_status':'publisher_name_metadata_not_person_or_company_binding',
        **extra}}


def parse_acl_xml(raw,source):
    """Authoritative collection/volume XML. Nested formatting is preserved as text."""
    try:
        if raw.lstrip().startswith(b'{'):
            blob=json.loads(raw)
            if blob.get('encoding')!='base64':raise ValueError('Git blob encoding is not base64')
            raw=base64.b64decode(''.join(blob['content'].split()),validate=True)
            git_sha=hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()
            if blob.get('sha') and blob['sha']!=git_sha:raise ValueError('Git blob hash does not match')
        # Modern authoritative XML uses a canonical URL comment, not a <url> child.
        parser=SafeET.DefusedXMLParser(target=TreeBuilder(insert_comments=True),forbid_dtd=True,forbid_entities=True,forbid_external=True)
        parser.feed(raw);root=parser.close()
    except Exception as exc:
        raise acquisition.AcquisitionError('Unsafe/incomplete ACL XML: '+type(exc).__name__,code='proceedings_parse_failed') from exc
    if root.tag!='collection':
        raise acquisition.AcquisitionError('ACL XML collection missing',code='proceedings_parse_failed')
    candidates,unparsed=[],[]
    for volume in root.findall('volume'):
        meta=volume.find('meta')
        venue=_text(meta.find('booktitle')) if meta is not None else None
        year=_text(meta.find('year')) if meta is not None else None
        month=_text(meta.find('month')) if meta is not None else None
        publication,precision=_date(year,month)
        for paper in volume.findall('paper'):
            identifier=_text(paper.find('url'))
            if not identifier:
                for child in paper:
                    if child.tag is Comment:
                        match=re.fullmatch(r'\s*https://aclanthology\.org/([^/]+)/?\s*',child.text or '')
                        if match:identifier=match[1];break
            title=_text(paper.find('title'))
            if not identifier or not title:
                unparsed.append({'reason':'paper_id_or_title_missing','collection':root.get('id'),'volume':volume.get('id'),'paper':paper.get('id')})
                continue
            url=urljoin(ACL,identifier.strip('/')+'/') if not identifier.startswith(('https://','http://')) else identifier
            official_id=urlsplit(url).path.strip('/')
            authors=[]
            for author in paper.findall('author'):
                first,last=_text(author.find('first')),_text(author.find('last'))
                name=' '.join(filter(None,[first,last]))
                if name:
                    authors.append({'name':name,'forenames':first,'keyname':last,'anthology_person_id':author.get('id'),'identity_status':'publisher_reported'})
            candidate=_base('acl:'+official_id,title,authors,_text(paper.find('abstract')),url,publication,precision,
                            venue,_text(paper.find('doi')),source,publisher=_text(meta.find('publisher')) if meta is not None else None,
                            collection_id=root.get('id'),volume_id=volume.get('id'),source_format='official_acl_xml',
                            acl_anthology_id=official_id,pages=_text(paper.find('pages')),bibtex_citation_key=_text(paper.find('bibkey')),
                            metadata_locator={'type':'xml','xpath':f"/collection[@id='{root.get('id')}']/volume[@id='{volume.get('id')}']/paper[@id='{paper.get('id')}']"},
                            abstract_status='publisher_metadata' if paper.find('abstract') is not None else 'not_present_in_export')
            candidates.append(candidate)
    return candidates,unparsed


def parse_bib(raw,source):
    try:
        database=bibtexparser.loads(raw.decode('utf-8-sig'))
    except Exception as exc:
        raise acquisition.AcquisitionError('Official BibTeX parse failed: '+type(exc).__name__,code='proceedings_parse_failed') from exc
    candidates,unparsed=[],[]
    for entry in database.entries:
        if entry.get('ENTRYTYPE','').lower() not in ('inproceedings','article'):
            continue
        identifier=entry.get('ID')
        title=entry.get('title')
        url=entry.get('url') or entry.get('URL')
        if not title or not url:
            unparsed.append({'reason':'paper_title_or_official_url_missing','raw_entry':entry})
            continue
        author_string=entry.get('author','')
        names=bib_author({'author':author_string})['author'] if author_string else []
        authors=[{'name':name,'identity_status':'bibliographic_name_not_verified'} for name in names]
        publication,precision=_date(entry.get('year'),entry.get('month'))
        official_id=urlsplit(url).path.strip('/') if source['provider']=='acl_anthology' else str(identifier)
        candidates.append(_base(('acl:' if source['provider']=='acl_anthology' else 'pmlr:')+official_id,
            latex_to_unicode(title),authors,entry.get('abstract'),url,publication,precision,entry.get('booktitle') or entry.get('journal'),entry.get('doi'),source,
            publisher=entry.get('publisher'),pages=entry.get('pages'),authors_raw=author_string,
            acl_anthology_id=official_id if source['provider']=='acl_anthology' else None,bibtex_citation_key=identifier,
            original_bibliographic_title=title,
            source_format='official_bibtex_export',raw_bibliographic_entry=entry,
            abstract_status='publisher_metadata' if entry.get('abstract') else 'not_present_in_export'))
    if not database.entries:
        raise acquisition.AcquisitionError('Official BibTeX export has no entries',code='proceedings_parse_failed')
    return candidates,unparsed


def parse_citeproc(raw,source):
    try:
        data=yaml.load(raw.decode('utf-8-sig'),Loader=getattr(yaml,'CSafeLoader',yaml.SafeLoader))
    except Exception as exc:
        raise acquisition.AcquisitionError('Official citeproc parse failed: '+type(exc).__name__,code='proceedings_parse_failed') from exc
    if isinstance(data,dict):
        data=data.get('references') or data.get('items') or list(data.values())
    if not isinstance(data,list):
        raise acquisition.AcquisitionError('Official citeproc record list missing',code='proceedings_parse_failed')
    candidates,unparsed=[],[]
    for item in data:
        if not isinstance(item,dict):
            unparsed.append({'reason':'citeproc_record_not_mapping','raw_entry':item});continue
        url=item.get('URL') or item.get('url')
        title=item.get('title')
        if not url or not title:
            unparsed.append({'reason':'paper_title_or_official_url_missing','raw_entry':item});continue
        issued=item.get('issued',{})
        if isinstance(issued,dict):
            parts=issued.get('date-parts',[])
            if parts and isinstance(parts[0],(list,tuple)):
                parts=parts[0]
        else:
            parts=[int(v) for v in str(issued).split('-') if v.isdigit()]
        if not isinstance(parts,(list,tuple)):
            parts=[]
        parts=list(parts)
        publication,precision=_date(*(parts+[None,None,None])[:3])
        authors=[]
        for person in item.get('author',[]):
            name=person.get('literal') or ' '.join(filter(None,[person.get('given'),person.get('family')]))
            if name:
                authors.append({'name':name,'identity_status':'publisher_reported','orcid':person.get('ORCID')})
        volume_key='v'+str(item.get('volume')) if item.get('volume') else urlsplit(url).path.strip('/').split('/')[0]
        candidate=_base('pmlr:'+volume_key+'/'+str(item.get('id') or url),title,authors,item.get('abstract'),url,publication,precision,
                 item.get('container-title'),item.get('DOI') or item.get('doi'),source,
                 publisher=item.get('publisher'),volume=item.get('volume'),pages=item.get('page'),
                 source_format='official_citeproc_export',raw_bibliographic_entry=_jsonable(item),
                 abstract_status='publisher_metadata' if item.get('abstract') else 'not_present_in_export')
        candidate['metadata']['pdf_url']=item.get('PDF') or item.get('pdf')
        candidates.append(candidate)
    return candidates,unparsed


def _valid_url(url,provider,xml=False):
    parts=urlsplit(url)
    allowed={'aclanthology.org'} if provider=='acl_anthology' else {'proceedings.mlr.press'}
    if xml and provider=='acl_anthology':
        allowed|={'raw.githubusercontent.com','github.com','api.github.com'}
    if parts.scheme!='https' or parts.hostname not in allowed or parts.username or parts.password:
        raise acquisition.AcquisitionError('Unsupported official proceedings URL',code='invalid_scope')
    if xml and parts.hostname in ('raw.githubusercontent.com','github.com') and not parts.path.startswith('/acl-org/acl-anthology/'):
        raise acquisition.AcquisitionError('ACL XML must come from its official repository',code='invalid_scope')
    if xml and parts.hostname=='api.github.com' and not re.match(r'^/repos/acl-org/acl-anthology/git/(?:trees|blobs)/[^/]+$',parts.path):
        raise acquisition.AcquisitionError('ACL Git objects must come from its official repository',code='invalid_scope')


def _acl_xml_manifest(scope):
    """Use untruncated Git trees; GitHub contents directory API stops at1000."""
    url=scope.get('xml_manifest_url') or 'https://api.github.com/repos/acl-org/acl-anthology/git/trees/master'
    provenance=[]
    # The explicit URL can be the already verified XML leaf tree. Otherwise walk
    # the actual data/xml entries and URLs returned by the root tree.
    steps=[] if scope.get('xml_manifest_url') else ['data','xml']
    for step in steps+[None]:
        _valid_url(url,'acl_anthology',xml=True)
        response=acquisition.fetch(url,16_000_000)
        try:tree=json.loads(response['body'])
        except (ValueError,TypeError) as exc:raise acquisition.AcquisitionError('Official ACL Git tree is not JSON',code='proceedings_manifest_failed') from exc
        if tree.get('truncated') is not False or not isinstance(tree.get('tree'),list):
            raise acquisition.AcquisitionError('Official ACL Git tree is truncated or missing',code='proceedings_manifest_truncated')
        provenance.append({key:response.get(key) for key in ('url','raw_sha256','raw_path','fetched_at')})
        if step:
            entry=next((item for item in tree['tree'] if item.get('path')==step and item.get('type')=='tree'),None)
            if not entry or not entry.get('url'):raise acquisition.AcquisitionError('Official ACL XML tree link missing',code='proceedings_manifest_failed')
            url=entry['url']
    years={str(year) for year in scope.get('years',[2024,2025,2026])}
    entries=[item for item in tree['tree'] if item.get('type')=='blob' and re.fullmatch(r'20\d{2}\.[^/]+\.xml',item.get('path','')) and item['path'][:4] in years]
    volumes=[]
    for entry in entries:
        _valid_url(entry['url'],'acl_anthology',xml=True)
        volumes.append({'url':entry['url'],'format':'xml','filename':entry['path'],'git_blob_sha':entry['sha']})
    if not volumes:raise acquisition.AcquisitionError('Official ACL XML tree has no requested-year files',code='proceedings_manifest_empty')
    return volumes,{'manifest_basis':'official_untruncated_git_tree','manifest_url':url,'manifest_git_tree_sha':tree.get('sha'),
        'manifest_sources':provenance,'requested_years':sorted(years),'xml_collection_count':len(volumes),
        'manifest_filter_boundary':'XML collection ID year, not first arXiv submission; each collection may contain multiple volumes'}


def _manifest(scope,provider):
    explicit=scope.get('xml_urls') or ([scope['xml_url']] if scope.get('xml_url') else None)
    if explicit:
        for url in explicit:_valid_url(url,provider,xml=True)
        return [{'url':url,'format':'xml'} for url in explicit],{'manifest_basis':'explicit_verified_xml_urls','requested_years':scope.get('years'),'xml_collection_count':len(explicit)}
    volumes=scope.get('volume_urls') or ([scope['volume_url']] if scope.get('volume_url') else None)
    if volumes:
        for url in volumes:_valid_url(url,provider)
        return [{'url':url,'format':'volume'} for url in volumes],{'manifest_basis':'explicit_official_volumes','requested_years':scope.get('years')}
    if provider=='acl_anthology' and (scope.get('xml_manifest_url') or not scope.get('manifest_url')):
        return _acl_xml_manifest(scope)
    manifest_url=scope.get('manifest_url') or (ACL if provider=='acl_anthology' else PMLR)
    _valid_url(manifest_url,provider)
    response=acquisition.fetch(manifest_url,64_000_000)
    soup=_soup(response['body'])
    years={str(y) for y in scope.get('years',[2024,2025,2026])}
    found=[]
    for anchor in soup.find_all('a',href=True):
        url=urljoin(response['url'],anchor['href']);parts=urlsplit(url)
        if provider=='acl_anthology':
            match=re.fullmatch(r'/(?:volumes/)?(20\d{2}\.[a-z0-9-]+)/?',parts.path)
            if parts.hostname!='aclanthology.org' or not match or match[1][:4] not in years:continue
        else:
            if parts.hostname!='proceedings.mlr.press' or not re.fullmatch(r'/v\d+/?',parts.path):continue
            text=anchor.parent.get_text(' ',strip=True) if anchor.parent else anchor.get_text(' ',strip=True)
            mentioned=set(re.findall(r'(?<!\d)20\d{2}(?!\d)',text))
            if mentioned and not mentioned.intersection(years):continue
        found.append({'url':url,'format':'volume'})
    found=list({item['url']:item for item in found}.values())
    if not found:
        raise acquisition.AcquisitionError('Official manifest has no matching volume links',code='proceedings_manifest_empty')
    return found,{'manifest_basis':'official_page_links','manifest_url':manifest_url,'manifest_raw_sha256':response['raw_sha256'],
                   'manifest_raw_path':response['raw_path'],'requested_years':sorted(years),
                   'manifest_filter_boundary':'ACL ID year/PMLR venue year when present; delayed publications require independent audit'}


def _assets(soup,response,provider):
    assets={}
    abstract_nodes={node['id']:node for node in soup.find_all(id=re.compile(r'^abstract-'))} if provider=='acl_anthology' else {}
    for block in soup.select('div.paper') if provider=='pmlr' else soup.select('div.d-sm-flex'):
        links=[{'url':urljoin(response['url'],anchor['href']),'text':anchor.get_text(' ',strip=True)} for anchor in block.find_all('a',href=True)]
        paper_url=next((link['url'] for link in links if (link['text']=='abs' if provider=='pmlr' else re.fullmatch(r'/(?:20\d{2}\.[a-z0-9-]+\.\d+)/',urlsplit(link['url']).path))),None)
        if paper_url:
            assets[paper_url]={'links':links,'pdf_url':next((link['url'] for link in links if urlsplit(link['url']).path.lower().endswith('.pdf')),None)}
            if provider=='acl_anthology':
                control=block.find(attrs={'data-bs-target':re.compile(r'^#abstract-')})
                abstract_node=abstract_nodes.get(control['data-bs-target'][1:]) if control else None
                if abstract_node:
                    assets[paper_url].update(abstract=abstract_node.get_text(' ',strip=True),abstract_status='official_volume_html_metadata',
                        abstract_source_locator={'type':'html','source_url':response['url'],'element_id':control['data-bs-target'][1:],
                                                 'raw_sha256':response['raw_sha256']})
    return assets


def _load_volume(item,provider):
    url=item['url'];_valid_url(url,provider,xml=item['format']=='xml')
    response=acquisition.fetch(url,64_000_000)
    if item['format']=='xml':
        return response,'xml',{},None
    soup=_soup(response['body'])
    exports=[]
    for anchor in soup.find_all('a',href=True):
        target=urljoin(response['url'],anchor['href']);path=urlsplit(target).path
        text=anchor.get_text(' ',strip=True).lower()
        if provider=='pmlr' and ('citeproc' in path or 'citeproc' in text):exports.append((0,target,'citeproc'))
        elif path.endswith('.bib') and (provider=='pmlr' or '/volumes/' in path or 'full' in text):exports.append((1,target,'bib'))
    if not exports:
        raise acquisition.AcquisitionError('Official volume has no supported metadata export link',code='proceedings_export_unavailable')
    _,export_url,format_name=sorted(exports)[0]
    _valid_url(export_url,provider)
    assets=_assets(soup,response,provider)
    publication=None
    description=soup.select_one('meta[name="description"]')
    text=description.get('content','') if description else ''
    match=re.search(r'Published as Volume\s+\d+.*?\bon\s+(\d{1,2})\s+([A-Za-z]+)\s+(20\d{2})',text,re.I)
    if match:
        publication,_=_date(match[3],match[2],match[1])
    export=acquisition.fetch(export_url,64_000_000)
    return export,format_name,assets,{'url':response['url'],'raw_sha256':response['raw_sha256'],'raw_path':response['raw_path'],
                                   'online_publication_date':publication,'publication_evidence':match[0] if match else None}


def _membership(metadata,scope):
    value=metadata.get('publication_date')
    if not value:
        return 'unknown_date_needs_review'
    if scope.get('years') and value[:4] not in {str(y) for y in scope['years']}:
        return 'outside_scope'
    if not scope.get('target_start') and not scope.get('target_end'):
        return 'configured_year_or_volume'
    start=date.fromisoformat(scope.get('target_start','1900-01-01'))
    end=date.fromisoformat(scope.get('target_end','2200-12-31'))
    parts=[int(v) for v in value.split('-')]
    if len(parts)==3:
        low=high=date(*parts)
    elif len(parts)==2:
        low=date(parts[0],parts[1],1);high=date(parts[0],parts[1],monthrange(*parts)[1])
    else:
        low=date(parts[0],1,1);high=date(parts[0],12,31)
    if high<start or low>end:
        return 'outside_scope'
    return 'in_window' if low>=start and high<=end else 'partial_date_boundary_requires_review'


def discover(scope,cursor=None,limit=100):
    cursor=cursor or {};provider=scope.get('provider')
    if provider not in ('acl_anthology','pmlr'):
        raise acquisition.AcquisitionError('Unknown proceedings provider',code='invalid_scope')
    if not 1<=int(limit)<=2000:
        raise acquisition.AcquisitionError('Metadata page size must be1..2000',code='invalid_scope')
    key=_fingerprint(scope)
    if cursor.get('scope_key') and cursor['scope_key']!=key:
        raise acquisition.AcquisitionError('Proceedings cursor belongs to another scope',code='invalid_cursor')
    if cursor.get('volumes'):
        volumes=cursor['volumes'];manifest=cursor['manifest']
    else:
        volumes,manifest=_manifest(scope,provider)
    volume_index=int(cursor.get('volume_index',0));offset=int(cursor.get('offset',0))
    if volume_index<0 or offset<0:
        raise acquisition.AcquisitionError('Negative proceedings cursor',code='invalid_cursor')
    if volume_index>=len(volumes):
        return {'candidates':[],'cursor':cursor,'exhausted':True,'coverage':dict(manifest,volumes_enumerated=len(volumes),volumes_completed=len(volumes),whole_provider_history_complete=False)}
    if cursor.get('export_raw_sha256'):
        digest=cursor['export_raw_sha256']
        if not re.fullmatch(r'[a-f0-9]{64}',digest):raise acquisition.AcquisitionError('Invalid metadata asset digest',code='invalid_cursor')
        path=acquisition.data_dir()/'raw'/digest
        raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=digest:raise acquisition.AcquisitionError('Metadata snapshot integrity error',code='snapshot_corrupt')
        response={'body':raw,**cursor['source']};format_name=cursor['format'];assets=cursor.get('assets',{});volume_source=cursor.get('volume_source')
    else:
        response,format_name,assets,volume_source=_load_volume(volumes[volume_index],provider)
    source={k:response.get(k) for k in ('url','raw_sha256','raw_path','fetched_at')};source['provider']=provider
    cache_dir=acquisition.data_dir()/'parsed-proceedings'
    cache_dir.mkdir(exist_ok=True)
    parsed_key=_fingerprint([source['raw_sha256'],source['url'],provider,format_name,PARSER_VERSION,
                             volume_source.get('raw_sha256') if volume_source else None])
    parsed_path=cache_dir/(parsed_key+'.json')
    if parsed_path.exists():
        parsed=json.loads(parsed_path.read_text('utf-8'))
        all_candidates,unparsed=parsed['candidates'],parsed['unparsed']
    else:
        if format_name=='xml':all_candidates,unparsed=parse_acl_xml(response['body'],source)
        elif format_name=='citeproc':all_candidates,unparsed=parse_citeproc(response['body'],source)
        else:all_candidates,unparsed=parse_bib(response['body'],source)
        if not assets and volume_source:
            volume_path=stored_path(volume_source['raw_path']).resolve()
            if not acquisition.allowed_raw_path(volume_path) or not volume_path.is_file():
                raise acquisition.AcquisitionError('Frozen volume HTML is unavailable',code='snapshot_missing')
            volume_raw=volume_path.read_bytes()
            if hashlib.sha256(volume_raw).hexdigest()!=volume_source['raw_sha256']:
                raise acquisition.AcquisitionError('Frozen volume HTML integrity error',code='snapshot_corrupt')
            assets=_assets(_soup(volume_raw),volume_source,provider)
        for candidate in all_candidates:
            if candidate['url'] in assets:
                candidate['metadata'].update(assets[candidate['url']])
                candidate['metadata']['volume_assets_source']=volume_source
            if volume_source and volume_source.get('online_publication_date'):
                candidate['metadata']['citation_issued_date']=candidate['metadata']['publication_date']
                candidate['metadata'].update(publication_date=volume_source['online_publication_date'],publication_date_precision='day',
                       publication_date_basis='official_volume_online_publication_date',publication_date_evidence=volume_source)
        try:
            with parsed_path.open('x',encoding='utf-8') as output:
                json.dump({'candidates':all_candidates,'unparsed':unparsed},output,ensure_ascii=False)
        except FileExistsError:
            pass
    raw_selected=all_candidates[offset:offset+int(limit)]
    selected,unmatched=[],[]
    for candidate in raw_selected:
        candidate['metadata']['last_synced_at']=source.get('fetched_at')
        candidate['metadata']['volume_manifest_url']=volumes[volume_index]['url']
        membership=_membership(candidate['metadata'],scope)
        candidate['metadata']['publication_window_membership']=membership
        if membership=='outside_scope':
            unmatched.append({'reason':'publication_date_outside_scope','candidate':candidate})
        else:
            selected.append(candidate)
    end=offset+len(raw_selected);volume_complete=end>=len(all_candidates)
    following={'scope_key':key,'volumes':volumes,'manifest':manifest,'volume_index':volume_index+(1 if volume_complete else 0),
               'offset':0 if volume_complete else end}
    if not volume_complete:
        following.update(export_raw_sha256=response['raw_sha256'],source=source,format=format_name,volume_source=volume_source)
    coverage={**manifest,'provider':provider,'endpoint':source['url'],'metadata_format':format_name,
              'manifest_unit':'xml_collection_file' if format_name=='xml' else 'proceedings_volume',
              'volume_url':volumes[volume_index]['url'],'volume_source':volume_source,
              'raw_sha256':response['raw_sha256'],'raw_path':response['raw_path'],'volumes_enumerated':len(volumes),
              'volumes_completed':following['volume_index'],'source_document_paper_count':len(all_candidates),
              'source_reported_total':None,'denominator_basis':'Full official metadata document, not local DB count',
              'complete_coverage_verifiable':False,'unparsed_record_count':len(unparsed),'page_start':offset,'page_count':len(selected),
              'upstream_records_in_page':len(raw_selected),'unmatched_in_page':len(unmatched),
              'publication_date_is_not_arxiv_submission':True,'model_filter_applied':False,'whole_provider_history_complete':False,
              'boundary':'Only frozen manifest volumes; not all conferences or all publication years. Unknown/partial dates retained; no PDF/fulltext analysis performed.',
              'parser':{'xml':'defusedxml/0.7.1','bib':'bibtexparser/'+bibtexparser.__version__,'citeproc':'PyYAML/'+yaml.__version__}[format_name]}
    return {'candidates':selected,'cursor':following,'exhausted':following['volume_index']>=len(volumes),
            'coverage':coverage,'unparsed_records':unparsed,'unmatched':unmatched}
