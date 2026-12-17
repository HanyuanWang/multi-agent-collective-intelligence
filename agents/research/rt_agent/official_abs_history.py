"""Strict official arXiv /abs Submission history, never the top-level date.

GET uses acquisition.fetch and its shared arXiv provider lock/cooldown. This
parser neither executes HTML scripts nor uses identifier prefixes as dates.
"""
from datetime import datetime,timezone
from email.utils import parsedate_to_datetime
import hashlib,re
from pathlib import Path
from .storage_paths import stored_path
from urllib.parse import urlencode,urlsplit
from bs4 import BeautifulSoup
from . import acquisition,paper_dedup

VERSION='arxiv-official-abs-history-1'
TRANSPORT_FAILURES={'network_error','dns_failed','request_deadline_exceeded'}
WEEKDAYS=('Mon','Tue','Wed','Thu','Fri','Sat','Sun')
RFC=re.compile(r'(?P<weekday>Mon|Tue|Wed|Thu|Fri|Sat|Sun),\s+(?:[1-9]|[12][0-9]|3[01])\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+[0-9]{4}\s+[0-9]{2}:[0-9]{2}:[0-9]{2}\s+(?:UTC|GMT|[+-][0-9]{4})(?!\w)')


def eligible_transport_failure(error):
    return (isinstance(error,acquisition.AcquisitionError) and error.code in TRANSPORT_FAILURES
            and error.request_started is not False)


def transport_failure(identifier,error):
    if not eligible_transport_failure(error):raise ValueError('Only actual transport failures allow official abs fallback')
    return {'provider':'arxiv_official_oai_getrecord','requested_arxiv_id':identifier,
      'source_url':'https://oaipmh.arxiv.org/oai?'+urlencode({'verb':'GetRecord','metadataPrefix':'arXivRaw','identifier':'oai:arXiv.org:'+identifier}),
      'code':error.code,'message':str(error),'retry_after':error.retry_after,
      'request_started':error.request_started,'observed_at':acquisition.utcnow(),
      'raw_response_available':False,'claim_boundary':'Failed OAI transport only, not a metadata record or empty result'}


def _reject(message):
    raise acquisition.AcquisitionError(message,code='abs_history_invalid')


def _official_identity(url,identifier):
    try:p=urlsplit(url)
    except (ValueError,TypeError):return False
    return (p.scheme=='https' and p.netloc=='arxiv.org' and not p.query and not p.fragment
            and p.path=='/abs/'+identifier)


def parse(response,identifier,transport_fallback_from=None):
    if paper_dedup.normalize_arxiv(identifier)!=identifier:_reject('Exact canonical arXiv ID required')
    if not _official_identity(response.get('url'),identifier):_reject('Response is not the exact official HTTPS abstract page')
    body=response.get('body');digest=response.get('raw_sha256');raw_path=response.get('raw_path')
    if not isinstance(body,bytes) or hashlib.sha256(body).hexdigest()!=digest:_reject('Abstract raw body SHA mismatch')
    path=stored_path(raw_path or '')
    if not acquisition.allowed_raw_path(path) or not path.is_file() or path.read_bytes()!=body:_reject('Preserved abstract raw source is missing or differs')
    try:fetched=datetime.fromisoformat(response['fetched_at'].replace('Z','+00:00'))
    except (KeyError,TypeError,ValueError):_reject('Source observation timestamp missing')
    if fetched.tzinfo is None:_reject('Source observation timestamp must have timezone')
    soup=BeautifulSoup(body,'html.parser')
    canonicals=soup.select('link[rel~=canonical]')
    if len(canonicals)!=1 or not _official_identity(canonicals[0].get('href'),identifier):_reject('Canonical page identity is missing or conflicts')
    citations=[v.get('content','').strip() for v in soup.select('meta[name="citation_arxiv_id"]')]
    explicit=[]
    for node in soup.select('.arxivid'):
        explicit.extend(re.findall(r'arXiv:([0-9]{4}\.[0-9]{4,5}(?:v[1-9][0-9]*)?|[a-z][a-z0-9.\-]*/[0-9]{7}(?:v[1-9][0-9]*)?)',node.get_text(' ',strip=True),re.I))
    claims=citations+explicit
    if not claims or any(paper_dedup.normalize_arxiv(value)!=identifier for value in claims):_reject('Explicit citation/page arXiv identity is missing or conflicts')
    histories=soup.select('.submission-history')
    if len(histories)!=1:_reject('Unique official Submission history section required')
    section=histories[0]
    heading=section.find(['h2','h3'])
    if heading is None or heading.get_text(' ',strip=True).casefold()!='submission history':_reject('Explicit Submission history heading required')
    # Whitespace normalization preserves the displayed original text; offsets
    # and quotes below refer to this frozen section text, never to a date inferred elsewhere.
    text=section.get_text(' ',strip=True);text=re.sub(r'\s+',' ',text)
    labels=list(re.finditer(r'\[v([1-9][0-9]*)\]',text))
    if not labels or len(re.findall(r'\[v[^\]]*\]',text))!=len(labels):_reject('Unparsed or missing explicit version labels')
    versions=[];seen=set()
    for i,label in enumerate(labels):
        number=int(label[1]);end=labels[i+1].start() if i+1<len(labels) else len(text)
        tail=text[label.end():end];leading=len(tail)-len(tail.lstrip());match=RFC.match(tail,leading)
        if match is None:_reject('Every explicit version needs a complete RFC timestamp')
        if len(list(RFC.finditer(tail)))!=1:_reject('Conflicting timestamps in one version entry')
        raw_date=match.group()
        try:when=parsedate_to_datetime(raw_date)
        except (ValueError,TypeError,OverflowError):_reject('Invalid RFC timestamp in Submission history')
        if when.tzinfo is None or WEEKDAYS[when.weekday()]!=match['weekday']:_reject('RFC weekday or timezone conflicts with calendar timestamp')
        when=when.astimezone(timezone.utc)
        if when>fetched.astimezone(timezone.utc):_reject('Version history timestamp is after source observation')
        if number in seen:_reject('Duplicate or conflicting version history entries')
        seen.add(number);quote=text[label.start():label.end()+match.end()]
        loc={'type':'css','selector':'.submission-history','section':'Submission history',
          'version':'v'+str(number),'version_index':i,'char_start':label.start(),'char_end':label.end()+match.end()}
        versions.append({'version':'v'+str(number),'date':when.isoformat().replace('+00:00','Z'),'raw_date':raw_date,
          'source_url':response['url'],'raw_sha256':digest,'raw_path':str(path),'quote':quote,'locator':loc})
    versions.sort(key=lambda v:int(v['version'][1:]))
    if [int(v['version'][1:]) for v in versions]!=list(range(1,len(versions)+1)):_reject('Version history must include explicit v1 and every subsequent version')
    moments=[datetime.fromisoformat(v['date'].replace('Z','+00:00')) for v in versions]
    if any(after<=before for before,after in zip(moments,moments[1:])):_reject('Version history has conflicting or non-increasing timestamps')
    title_nodes=soup.select('meta[name="citation_title"]');titles={n.get('content','').strip() for n in title_nodes if n.get('content','').strip()}
    if len(titles)!=1:_reject('Unambiguous official citation title is required')
    title=next(iter(titles));latest=versions[-1]['version'];resolved=identifier+latest
    if any(re.search(r'v[1-9][0-9]*$',value) and not value.endswith(latest) for value in claims):_reject('Explicit page version conflicts with complete history')
    locator={'type':'css','selector':'.submission-history','section':'Submission history','char_start':0,'char_end':len(text)}
    meta={'metadata_source':'arxiv_official_abs_history','metadata_parser':VERSION,'arxiv_id':resolved,'canonical_arxiv_id':identifier,
      'arxiv_version':latest,'version_status':'explicit_upstream_submission_history','title':title,
      'first_submitted_at':versions[0]['date'],'first_submission_status':'verified_submission_history',
      'version_at':versions[-1]['date'],'latest_version_at':versions[-1]['date'],'version_history':versions,
      'source_url':response['url'],'source_version':'sha256:'+digest,'raw_sha256':digest,'raw_path':str(path),
      'last_synced_at':response['fetched_at'],'metadata_locator':locator,
      'submission_history_evidence':{'quote':text,'locator':locator,'raw_sha256':digest,'raw_path':str(path),'source_url':response['url']},
      'identity_evidence':{'canonical_URL':canonicals[0]['href'],'citation_arxiv_ids':citations,'explicit_page_ids':explicit},
      'content_status':'metadata_only','fulltext_analyzed':False,'pdf_url':'https://arxiv.org/pdf/'+resolved,
      'html_url':'https://arxiv.org/html/'+resolved,'claim_boundary':'Only explicit official Submission history verifies v1; no date inferred from citation_date, Atom or arXiv ID prefix'}
    authors=[n.get('content','').strip() for n in soup.select('meta[name="citation_author"]') if n.get('content','').strip()]
    if authors:meta['authors']=[{'name':v,'identity_status':'source_reported_unverified'} for v in authors]
    subjects=soup.select_one('.subjects')
    categories=re.findall(r'\(([a-z][a-z0-9.\-]*\.[A-Z]{2})\)',subjects.get_text(' ',strip=True)) if subjects else []
    if categories:meta['categories']=list(dict.fromkeys(categories))
    abstract=soup.select_one('blockquote.abstract')
    if abstract:meta['abstract']=re.sub(r'^Abstract:\s*','',abstract.get_text(' ',strip=True))
    coverage={'provider':'arxiv_official_abs_history','parser':VERSION,'source_url':response['url'],'raw_sha256':digest,'raw_path':str(path),
      'fetched_at':response['fetched_at'],'canonical_arxiv_id':identifier,'source_count':1,'complete_version_entries':len(versions),
      'explicit_v1_history':True,'history_quote':text,'history_locator':locator,'identity_evidence':meta['identity_evidence'],
      'not_a_fulltext_analysis':True,**acquisition.response_provenance(response)}
    if transport_fallback_from:
        meta['transport_fallback_from']=dict(transport_fallback_from);coverage['transport_fallback_from']=dict(transport_fallback_from)
    return {'candidate':{'kind':'paper','url':'https://arxiv.org/abs/'+resolved,'title':title,'metadata':meta},
      'coverage':coverage,'raw_sha256':digest,'raw_path':str(path)}


def fetch_record(identifier,transport_fallback_from=None):
    if paper_dedup.normalize_arxiv(identifier)!=identifier:raise ValueError('Exact canonical arXiv ID required')
    response=acquisition.fetch('https://arxiv.org/abs/'+identifier,12_000_000)
    return parse(response,identifier,transport_fallback_from)
