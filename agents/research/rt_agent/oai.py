"""Official arXiv OAI-PMH metadata harvesting, with durable caller-owned cursors.

The protocol/schema parser uses the installed PSFL-licensed defusedxml library.
Network requests reuse this application's pinned-public-IP transport and shared
arXiv rate/cooldown state. OAI modification dates never become submission dates.
See https://info.arxiv.org/help/oa/index.html (March 2025 interface rewrite).
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode
from xml.etree.ElementTree import tostring

from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException

from . import acquisition

BASE_URL = 'https://oaipmh.arxiv.org/oai'
PARSER = 'defusedxml/0.7.1'
CORE_CATEGORIES = ('cs.AI','cs.LG','cs.CL','cs.CV','cs.RO','cs.MA','cs.IR','stat.ML')
CROSS_CATEGORIES = ('cs.DC','cs.PF','cs.CR','cs.NE','cs.HC')
SCIENCE_PREFIXES = ('cond-mat.','physics.','astro-ph.','q-bio.','q-bio','quant-ph','math.')
NS = {'oai':'http://www.openarchives.org/OAI/2.0/'}
ID = re.compile(r'(?:\d{4}\.\d{4,5}|[a-z][a-z.\-]+/\d{7})(?:v\d+)?', re.I)


class OAIError(acquisition.AcquisitionError):
    def __init__(self, message, *, code='oai_error', retry_after=None):
        super().__init__(message,code=code,retry_after=retry_after)
        self.oai_code = code


def _text(node, local):
    if node is None:
        return None
    child = next((child for child in node if child.tag.rsplit('}',1)[-1] == local), None)
    value = ''.join(child.itertext()).strip() if child is not None else ''
    return value or None


def _children(node, local):
    return [child for child in node if child.tag.rsplit('}',1)[-1] == local] if node is not None else []


def _date(value):
    if not value:
        return None
    value = value.strip()
    try:
        parsed = datetime.fromisoformat(value.replace('Z','+00:00'))
        return parsed.date().isoformat() if len(value)==10 else parsed.isoformat()
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).isoformat()
        except (ValueError,TypeError,OverflowError):
            return None


def _day(value, name):
    if value is None or value=='':
        return None
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError as exc:
        raise OAIError(name+' must use YYYY-MM-DD',code='invalid_scope') from exc


def _root(raw, verb):
    try:
        root = SafeET.fromstring(raw,forbid_dtd=True,forbid_entities=True,forbid_external=True)
    except (DefusedXmlException,SafeET.ParseError,ValueError) as exc:
        raise OAIError('OAI XML is incomplete or unsafe: '+type(exc).__name__,code='oai_parse_failed') from exc
    if root.tag != '{'+NS['oai']+'}OAI-PMH':
        raise OAIError('Response is not an OAI-PMH 2.0 envelope',code='oai_invalid_envelope')
    request = root.find('oai:request',NS)
    if request is not None and request.get('verb') and request.get('verb')!=verb:
        raise OAIError('OAI response verb differs from requested verb',code='oai_response_mismatch')
    errors = root.findall('oai:error',NS)
    if errors:
        codes = [item.get('code','unknown') for item in errors]
        if verb=='ListRecords' and codes==['noRecordsMatch']:
            return root, True
        message = '; '.join((item.get('code','unknown')+': '+''.join(item.itertext()).strip()) for item in errors)
        raise OAIError(message[:1000],code=codes[0])
    return root, False


def _get(params):
    url = BASE_URL+'?'+urlencode(params)
    try:
        return acquisition.fetch(url,64_000_000)
    except acquisition.AcquisitionError as exc:
        if exc.code in ('http_503','service_unavailable'):
            raise OAIError('OAI upstream unavailable; preserve checkpoint and Retry-After',
                           code='oai_service_unavailable',retry_after=exc.retry_after or 300) from exc
        raise


def _source(response, root):
    return {'endpoint':response['url'],'raw_sha256':response.get('raw_sha256'),
            'raw_path':response.get('raw_path'),'fetched_at':response.get('fetched_at'),
            'response_date':root.findtext('oai:responseDate',None,NS), 'parser':PARSER}


def identify():
    response = _get({'verb':'Identify'})
    root,_ = _root(response['body'],'Identify')
    node = root.find('oai:Identify',NS)
    if node is None:
        raise OAIError('Identify block missing',code='oai_parse_failed')
    return {'repository_name':_text(node,'repositoryName'),'base_url':_text(node,'baseURL'),
            'protocol_version':_text(node,'protocolVersion'),'earliest_datestamp':_text(node,'earliestDatestamp'),
            'deleted_record_policy':_text(node,'deletedRecord'),'granularity':_text(node,'granularity'),
            **_source(response,root)}


def list_formats():
    response = _get({'verb':'ListMetadataFormats'})
    root,_ = _root(response['body'],'ListMetadataFormats')
    node = root.find('oai:ListMetadataFormats',NS)
    if node is None:
        raise OAIError('Metadata format list missing',code='oai_parse_failed')
    items = [{'prefix':_text(item,'metadataPrefix'),'schema':_text(item,'schema'),
              'namespace':_text(item,'metadataNamespace')} for item in _children(node,'metadataFormat')]
    return {'items':items,**_source(response,root)}


def list_sets(cursor=None):
    """One protocol page. Preserve its opaque token if ListSets is paginated."""
    params = {'verb':'ListSets'}
    token = (cursor or {}).get('resumption_token')
    if token:
        params['resumptionToken'] = token
    response = _get(params)
    root,_ = _root(response['body'],'ListSets')
    node = root.find('oai:ListSets',NS)
    if node is None:
        raise OAIError('Set list missing',code='oai_parse_failed')
    items = [{'set_spec':_text(item,'setSpec'),'name':_text(item,'setName')} for item in _children(node,'set')]
    resumption = node.find('oai:resumptionToken',NS)
    following = (resumption.text or '').strip() if resumption is not None else None
    return {'items':items,'cursor':{'resumption_token':following or None},'exhausted':not following,**_source(response,root)}


def resolve_category_sets(sets, categories):
    """Resolve only currently advertised leaf sets, never invent a setSpec."""
    mapping,missing = {},[]
    for category in categories:
        archive,separator,leaf = category.partition('.')
        exact = [row['set_spec'] for row in sets if row.get('set_spec')==category]
        if not separator and len(exact)==1:
            mapping[category] = exact[0]
            continue
        matches = [row['set_spec'] for row in sets if row.get('set_spec') and
                   ((separator and row['set_spec'].endswith(':'+archive+':'+leaf)) or
                    (not separator and row['set_spec'].split(':')[-1]==category))]
        if len(matches)==1:
            mapping[category] = matches[0]
        else:
            missing.append({'category':category,'reason':'set_not_uniquely_advertised','matches':matches})
    return {'mapping':mapping,'missing':missing}


def _record(record,index,scope,source,*,verb='ListRecords'):
    header = record.find('oai:header',NS)
    if header is None:
        raise OAIError('Record header missing',code='oai_record_invalid')
    identifier = _text(header,'identifier')
    datestamp = _text(header,'datestamp')
    sets = [node.text for node in _children(header,'setSpec') if node.text]
    raw_xml = tostring(record,encoding='unicode')
    locator = {'type':'oai_metadata','oai_identifier':identifier,'record_index':index,
               'metadata_prefix':scope.get('metadata_prefix','arXivRaw'), 'xml_path':f'/OAI-PMH/{verb}/record[{index+1}]'}
    if header.get('status')=='deleted':
        return {'deleted':True,'oai_identifier':identifier,'oai_datestamp':datestamp,
                'set_specs':sets,'raw_metadata_xml':raw_xml,'source_url':source['endpoint'],'locator':locator,
                'claim_boundary':'OAI metadata deletion is not proof of scientific retraction'}
    metadata = record.find('oai:metadata',NS)
    if metadata is None or not len(metadata):
        raise OAIError('Record metadata missing',code='oai_record_invalid')
    body = metadata[0]
    actual_prefix = body.tag.rsplit('}',1)[-1]
    if actual_prefix not in ('arXiv','arXivRaw'):
        raise OAIError('Unsupported actual metadata format: '+actual_prefix,code='oai_format_unsupported')
    arxiv_id = _text(body,'id') or re.sub(r'^oai:arxiv\.org:','',identifier or '',flags=re.I)
    if not ID.fullmatch(arxiv_id):
        raise OAIError('Record arXiv ID unresolved',code='oai_identity_unresolved')
    canonical = re.sub(r'v\d+$','',arxiv_id)
    versions = []
    for node in _children(body,'version'):
        label = node.get('version')
        if not label or not re.fullmatch(r'v[1-9]\d*',label):
            continue
        raw_date = _text(node,'date')
        versions.append({'version':label,'date':_date(raw_date),'raw_date':raw_date,
                         'size':_text(node,'size'),'source_url':source['endpoint'],'locator':dict(locator,version=label)})
    versions.sort(key=lambda row:int(row['version'][1:]))
    explicit = re.search(r'v\d+$',arxiv_id)
    latest_version = versions[-1]['version'] if versions else explicit[0] if explicit else None
    created_claim=_date(_text(body,'created'))
    v1_date=next((v['date'] for v in versions if v['version']=='v1'),None)
    first = v1_date or created_claim
    latest = versions[-1]['date'] if versions else _date(_text(body,'updated'))
    title = _text(body,'title')
    abstract = _text(body,'abstract')
    if not title:
        raise OAIError('Record title missing',code='oai_record_invalid')
    categories = (_text(body,'categories') or '').split()
    author_node = next(iter(_children(body,'authors')),None)
    authors,raw_authors = [],None
    if author_node is not None:
        structured = _children(author_node,'author')
        if structured:
            for author in structured:
                keyname = _text(author,'keyname') or ''
                forenames = _text(author,'forenames') or ''
                name = ' '.join(filter(None,[forenames,keyname]))
                if name:
                    affiliations = [''.join(a.itertext()).strip() for a in _children(author,'affiliation')]
                    authors.append({'name':name,'forenames':forenames,'keyname':keyname,
                                    'suffix':_text(author,'suffix'),'affiliation':'; '.join(affiliations) or None,
                                    'affiliations':affiliations,'identity_status':'source_reported_unverified'})
        else:
            raw_authors = ''.join(author_node.itertext()).strip() or None
    doi = _text(body,'doi')
    journal = _text(body,'journal-ref')
    resolved = canonical+(latest_version or '')
    meta = {'arxiv_id':resolved,'canonical_arxiv_id':canonical,'arxiv_version':latest_version,
            'version_status':'explicit_upstream' if latest_version else 'not_provided_by_format',
            'title':title,'authors':authors,'authors_raw':raw_authors,'author_display':raw_authors,
            'author_parsing_status':'structured_source_names' if authors else 'raw_text_requires_normalization',
            'first_submitted_at':first,'version_at':latest,'latest_version_at':latest,'version_history':versions,
            'source_created_at':created_claim,'first_submission_status':'verified_v1_history' if v1_date else 'unverified_source_claim',
            'categories':categories,'doi':doi,'journal_reference':journal,
            'publication_status':'journal_reference_reported_unverified' if journal else 'preprint_unverified',
            'abstract':abstract,'comments':_text(body,'comments'),'report_number':_text(body,'report-no'),
            'license':_text(body,'license'),'pdf_url':'https://arxiv.org/pdf/'+resolved,
            'html_url':'https://arxiv.org/html/'+resolved,'project_links_status':'not_extracted_from_metadata',
            'links':[{'url':'https://arxiv.org/abs/'+resolved,'rel':'alternate'},
                     {'url':'https://arxiv.org/pdf/'+resolved,'rel':'pdf'},
                     {'url':'https://arxiv.org/html/'+resolved,'rel':'html'}],
            'oai_identifier':identifier,'oai_datestamp':datestamp,'oai_set_specs':sets,
            'oai_metadata_prefix':actual_prefix,'metadata_source':'arxiv_official_oai_pmh',
            'source_url':source['endpoint'],'last_synced_at':source.get('fetched_at'),
            'raw_sha256':source.get('raw_sha256'),'raw_path':source.get('raw_path'),
            'oai_response_date':source.get('response_date'),'raw_metadata_xml':raw_xml,
            'metadata_locator':locator,'content_status':'metadata_only','fulltext_analyzed':False}
    return {'url':'https://arxiv.org/abs/'+resolved,'kind':'paper','title':title,'metadata':meta}


def parse_page(raw,scope,cursor=None,response=None):
    """Parse a whole upstream page. No user batch or model selection truncates it."""
    cursor = cursor or {}
    root,empty = _root(raw,'ListRecords')
    response = response or {'url':BASE_URL,'raw_sha256':hashlib.sha256(raw).hexdigest(),'fetched_at':None,'raw_path':None}
    source = _source(response,root)
    node = root.find('oai:ListRecords',NS)
    if node is None and not empty:
        raise OAIError('ListRecords block missing',code='oai_parse_failed')
    records = node.findall('oai:record',NS) if node is not None else []
    token_node = node.find('oai:resumptionToken',NS) if node is not None else None
    token = (token_node.text or '').strip() if token_node is not None else None
    total_text = token_node.get('completeListSize') if token_node is not None else None
    total = int(total_text) if total_text and total_text.isdigit() else 0 if empty else None
    candidates,unmatched,deleted,unparsed = [],[],[],[]
    target_start = _day(scope.get('target_start'),'target_start')
    target_end = _day(scope.get('target_end'),'target_end')
    exact_categories = scope.get('categories') or ([scope['category']] if scope.get('category') else None)
    if isinstance(exact_categories,str):
        exact_categories = exact_categories.split()
    for index,record in enumerate(records):
        try:
            item = _record(record,index,scope,source)
        except OAIError as exc:
            unparsed.append({'record_index':index,'reason':exc.code,'error':str(exc),
                             'raw_metadata_xml':tostring(record,encoding='unicode')})
            continue
        if item.get('deleted'):
            deleted.append(item)
            continue
        meta = item['metadata']
        categories = set(meta['categories'])
        first = (meta['first_submitted_at'] or '')[:10]
        in_window = bool(first and (not target_start or first>=target_start) and (not target_end or first<=target_end))
        revision_in_window = any(v['date'] and (not target_start or v['date'][:10]>=target_start) and
                                 (not target_end or v['date'][:10]<=target_end) for v in meta['version_history'])
        if not first or meta['first_submission_status']!='verified_v1_history':
            meta['target_membership'] = 'submission_date_unknown_needs_review'
        elif in_window:
            meta['target_membership'] = 'first_submission_in_window'
        elif scope.get('include_revisions_of_older_papers') and revision_in_window:
            meta['target_membership'] = 'older_work_revised_in_window'
        else:
            unmatched.append({'reason':'first_submission_outside_target_window','candidate':item})
            continue
        if exact_categories and categories and not categories.intersection(exact_categories):
            unmatched.append({'reason':'outside_requested_categories','candidate':item})
            continue
        if categories.intersection(CORE_CATEGORIES):
            meta['scope_class'] = 'core'
            meta['ai_relevance_status'] = 'core_category_membership'
        else:
            meta['scope_class'] = 'cross_discipline_candidate'
            meta['ai_relevance_status'] = 'undetermined_requires_topic_evidence'
        candidates.append(item)
    seen = int(cursor.get('records_seen',0))+len(records)
    prior_total = cursor.get('reported_total')
    inconsistent = bool(cursor.get('source_total_inconsistent')) or bool(prior_total is not None and total is not None and prior_total!=total)
    reported = total if total is not None else prior_total
    if reported is not None and seen>reported:
        inconsistent = True
    exhausted = not token
    coverage = {**source,'provider':'arxiv_oai_pmh','set_spec':scope.get('set_spec'),
                'metadata_prefix':scope.get('metadata_prefix','arXivRaw'),
                'datestamp_from':scope.get('start_datestamp'),'datestamp_until':scope.get('end_datestamp'),
                'target_submission_start':target_start,'target_submission_end':target_end,
                'records_in_page':len(records),'records_seen':seen,'matched_in_page':len(candidates),
                'unmatched_in_page':len(unmatched),'deleted_in_page':len(deleted),'unparsed_record_count':len(unparsed),
                'source_reported_total':reported,'source_total':None if inconsistent else reported,
                'source_total_inconsistent':inconsistent,'source_total_basis':'OAI modification-date result records, not target submission-year work count',
                'target_expected_total':None,'complete_coverage_verifiable':False,
                'coverage_verification_status':'source_total_unavailable' if reported is None else 'requires_submission_filter_and_independent_audit',
                'pagination_complete':exhausted,'protocol_empty_result':empty,'has_resumption_token':bool(token),
                'token_expiration_date':token_node.get('expirationDate') if token_node is not None else None,
                'resumption_tokens_expire_daily':True,'model_filter_applied':False,'fulltext_acquired':False,
                'boundary':'OAI datestamp is record modification, never submission date. Current article metadata may include later revisions; preserve version history. This page is not the completed two-year corpus.'}
    next_cursor = {'resumption_token':token or None,'records_seen':seen,'pages_seen':int(cursor.get('pages_seen',0))+1,
                   'reported_total':reported,'source_total_inconsistent':inconsistent,'last_response_date':source['response_date']}
    if cursor.get('scope_fingerprint'):
        next_cursor['scope_fingerprint'] = cursor['scope_fingerprint']
    return {'candidates':candidates,'cursor':next_cursor,'exhausted':exhausted,'coverage':coverage,
            'unmatched':unmatched,'deleted_records':deleted,'unparsed_records':unparsed,
            'raw_sha256':source['raw_sha256'],'raw_path':source['raw_path'],'source_url':source['endpoint']}


def fetch_record(identifier,metadata_prefix='arXivRaw'):
    identifier=re.sub(r'v\d+$','',identifier)
    if not ID.fullmatch(identifier) or metadata_prefix not in ('arXiv','arXivRaw'):
        raise OAIError('Invalid official record request',code='invalid_scope')
    response=_get({'verb':'GetRecord','metadataPrefix':metadata_prefix,'identifier':'oai:arXiv.org:'+identifier})
    root,_=_root(response['body'],'GetRecord')
    node=root.find('oai:GetRecord/oai:record',NS)
    if node is None:raise OAIError('GetRecord has no record',code='oai_record_invalid')
    source=_source(response,root)
    candidate=_record(node,0,{'metadata_prefix':metadata_prefix},source,verb='GetRecord')
    return {'candidate':candidate,'coverage':dict(source,provider='arxiv_official_oai_getrecord',metadata_prefix=metadata_prefix),
            'raw_sha256':source['raw_sha256'],'raw_path':source['raw_path']}


def fetch_page(scope,cursor=None):
    cursor = cursor or {}
    prefix = scope.get('metadata_prefix','arXivRaw')
    if prefix not in ('arXiv','arXivRaw'):
        raise OAIError('Use an advertised arXiv/arXivRaw format; Dublin Core lacks required dates',code='invalid_scope')
    start = _day(scope.get('start_datestamp'),'start_datestamp')
    end = _day(scope.get('end_datestamp'),'end_datestamp')
    if start and end and start>end:
        raise OAIError('Modification-date range is reversed',code='invalid_scope')
    normalized={k:scope.get(k) for k in ('set_spec','target_start','target_end','categories','category','include_revisions_of_older_papers')}
    normalized.update(metadata_prefix=prefix,start_datestamp=start,end_datestamp=end)
    fingerprint = hashlib.sha256(json.dumps(normalized,sort_keys=True).encode()).hexdigest()
    if cursor.get('scope_fingerprint') and cursor['scope_fingerprint']!=fingerprint:
        raise OAIError('Cursor belongs to another OAI partition',code='invalid_cursor')
    params = {'verb':'ListRecords'}
    token = cursor.get('resumption_token')
    if token:
        if not isinstance(token,str) or len(token)>32768 or any(ord(char)<32 for char in token):
            raise OAIError('Invalid opaque resumption token',code='invalid_cursor')
        # OAI protocol forbids combining an opaque token with initial arguments.
        params['resumptionToken'] = token
    else:
        params['metadataPrefix'] = prefix
        if scope.get('set_spec'):
            params['set'] = scope['set_spec']
        if start:
            params['from'] = start
        if end:
            params['until'] = end
    response = _get(params)
    page = parse_page(response['body'],scope,dict(cursor,scope_fingerprint=fingerprint),response)
    return page
