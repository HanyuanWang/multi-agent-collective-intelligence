"""Recover a verified publisher template from already saved public DOM, offline.

These are new processing versions of existing URLs, never new live fetches.
The original source, storage permission, response receipt and old version remain
available. No request-budget debit, remote call, source enabling or model call
is made by this module.
"""
from __future__ import annotations

import copy
import hashlib
import html
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

import wi_db as db
from wi_acquisition import parse_document, canonical_url

MONTHS={name:index for index,name in enumerate(('January','February','March','April','May','June',
    'July','August','September','October','November','December'),1)}
NAVIGATION={'portfolio','insights','all','subscribe','subscription','archive','about','contact','page','news'}


def _sha(value):
    return hashlib.sha256(value if isinstance(value,bytes) else value.encode('utf-8')).hexdigest()


def _date_from_header(text):
    match=re.search(r'PUBLISHED ON:\s*([A-Za-z]+)\s+(\d{1,2}),\s+(\d{4})(?:\b|$)',text)
    if not match or match[1] not in MONTHS:return None
    try:return date(int(match[3]),MONTHS[match[1]],int(match[2])).isoformat()
    except ValueError:return None


def reprocess_document(row):
    """Return a derived body only when all observed Accel template checks pass."""
    url=row.get('url','');p=urlsplit(url)
    slug=p.path.rstrip('/').rsplit('/',1)[-1]
    if (p.scheme!='https' or p.hostname not in ('www.accel.com','accel.com') or p.username or p.password
        or p.port not in (None,443) or p.query or not re.fullmatch(r'/news/[^/]+/?',p.path)
        or slug.lower() in NAVIGATION or re.fullmatch(r'page[-_]?\d+',slug,re.I)):
        return None
    original=row.get('document') or {}
    if (row.get('source_kind',original.get('source_kind'))!='official'
        or original.get('metadata',{}).get('content_storage_allowed') is not True
        or original.get('metadata',{}).get('provider')!='public_url'
        or not original.get('html')):return None
    soup=BeautifulSoup(original['html'],'html.parser')
    mains=soup.select('main');headings=soup.select('h1')
    if len(mains)!=1 or len(headings)!=1:return None
    heading=headings[0]
    if heading.find_parent('main') is not mains[0]:return None
    title=heading.get_text(' ',strip=True)
    if not title or title!=(row.get('title') or original.get('title')):return None
    card=heading.find_parent(lambda tag:tag.name=='div' and 'bg-accel-white' in (tag.get('class') or []))
    if not card or card.find_parent('main') is not mains[0]:return None
    if len(card.select('h1'))!=1 or len(card.select('p'))<2:return None
    header=heading.parent
    reported_date=_date_from_header(header.get_text(' ',strip=True)) if header else None
    if not reported_date:return None
    if 'You might also like:' in card.get_text(' ',strip=True):return None
    if any(card.find_parent(tag) for tag in ('nav','aside','footer')):return None
    fragment=str(card)
    # The semantic wrapper records the verified publisher-template extraction;
    # it is derived markup, never a claim that the server supplied <article>.
    derived=parse_document('<title>'+html.escape(title)+'</title><article>'+fragment+'</article>',
                           url,source_kind='official',title=title)
    if not derived.get('analysis_allowed'):return None
    metadata=copy.deepcopy(original.get('metadata',{}))
    metadata.update(derived.get('metadata',{}))
    metadata.update(provider='public_url',original_acquisition_method='public_url',
        processing_method='offline_snapshot_reparse',offline_snapshot_reparse=True,live_request_sent=False,
        reported_publication_date=reported_date,publication_date_basis='publisher_visible_PUBLISHED_ON_header',
        publication_time_precision='date_only',publication_timezone=None,
        offline_reprocess={'source_article_id':row.get('id'),'source_article_version':row.get('version'),
            'source_content_hash':row.get('content_hash') or original.get('content_hash'),
            'source_html_sha256':_sha(original['html']),'selected_fragment_sha256':_sha(fragment),
            'template':'accel_single_h1_published_header_bg_accel_white_card',
            'network_requests':0,'observed_at':datetime.now(timezone.utc).isoformat(),
            'original_version_preserved':True})
    assets=copy.deepcopy(derived.get('assets',[]));seen={(a.get('type'),a.get('url')) for a in assets}
    for asset in original.get('assets',[]):
        key=(asset.get('type'),asset.get('url'))
        if key not in seen:assets.append(copy.deepcopy(asset));seen.add(key)
    for asset in assets:asset['verified']=False
    # An unzoned visible date does not supply an instant. Preserve a previously
    # explicit timestamp; otherwise keep the date-only evidence in metadata.
    derived.update(metadata=metadata,acquisition_method='public_url',
        publisher=original.get('publisher') or 'Accel',author=original.get('author',''),
        published_at=original.get('published_at'),collected_at=original.get('collected_at'),
        assets=assets,allow_model=False,
        integrity_status='TEXT_COMPLETE_ASSETS_PARTIAL' if assets else 'FULL_VERIFIED')
    derived['integrity_checks'].update(publisher_template_verified=True,
        template_unique_h1_matches=True,template_visible_published_header=True,
        related_cards_excluded=True,body_completeness_basis='saved_publisher_article_card')
    return derived


def candidate_documents():
    """Read current candidate versions without touching rows or the network."""
    rows=db.rows("""SELECT * FROM articles WHERE source_kind='official' AND integrity_status='PARTIAL_CONTENT'
        AND (url LIKE %s OR url LIKE %s) AND duplicate_of IS NULL ORDER BY collected_at,id""",
        ('https://www.accel.com/news/%','https://accel.com/news/%'))
    result=[];rejected=[]
    for row in rows:
        document=reprocess_document(row)
        if document is None:rejected.append(row['id']);continue
        result.append({'article':row,'document':document})
    return {'candidates':result,'rejected_article_ids':rejected,'network_requests':0}


def queue_reprocess_jobs():
    """Persist derived document work; caller explicitly authorizes this mutation."""
    selection=candidate_documents();jobs=[]
    for candidate in selection['candidates']:
        row=candidate['article'];document=candidate['document']
        previous=db.one("""SELECT source_id,payload FROM jobs WHERE result->>'article_id'=%s
            ORDER BY updated_at DESC LIMIT 1""",(row['id'],)) or {}
        prior=previous.get('payload') or {}
        payload={key:prior[key] for key in ('account_id','scope_version','directory_id') if prior.get(key)}
        payload.update(document=document,channel_id='local_processing',processing_method='offline_snapshot_reparse',
            original_article_id=row['id'],original_article_version=row['version'],
            original_html_sha256=document['metadata']['offline_reprocess']['source_html_sha256'])
        key='offline-accel-reprocess:'+row['id']+':'+str(row['version'])+':'+payload['original_html_sha256']
        item=db.enqueue('document',payload,key,previous.get('source_id'))
        jobs.append({'id':item['id'],'article_id':row['id'],'old_version':row['version'],'url':row['url']})
    return {'queued':len(jobs),'job_ids':[job['id'] for job in jobs],'jobs':jobs,
            'rejected_article_ids':selection['rejected_article_ids'],
            'network_requests':0,'new_url_collection_claimed':False}


def prepare_36kr_archive():
    """Prepare one verified local public archive for review, without enqueueing."""
    workspace=db.ROOT.parent
    evidence=workspace/'data/sourcing/b4463b8a5e6e44bc8acffe7d943de85a/evidence.json'
    data=json.loads(evidence.read_text('utf-8-sig'));records=data.get('documents',[])
    records=list(records.values()) if isinstance(records,dict) else records
    expected='https://www.36kr.com/p/3984454407158787'
    if db.one('SELECT id FROM articles WHERE url=%s AND analysis_allowed AND duplicate_of IS NULL LIMIT 1',(expected,)):
        return None
    record=next((r for r in records if canonical_url(r.get('url',''))==expected),None)
    if not record:raise ValueError('原本地证据清单没有预期36氪来源，未猜测匹配')
    text_path=Path(record['text_path']).resolve()
    if not text_path.is_relative_to((workspace/'data/sourcing').resolve()) or not text_path.is_file():
        raise ValueError('归档正文超出原公开证据目录')
    # The existing manifest hashes decoded text with universal newline handling.
    raw=text_path.read_bytes();text=text_path.read_text('utf-8-sig')
    if _sha(text)!=record.get('sha256'):raise ValueError('公开归档与原证据文本哈希不一致')
    if '36氪经授权发布' not in text or 'APPSO' not in text:raise ValueError('缺少原文件中的转载来源依据')
    document=parse_document(text,expected,'manual',format='text',title=record['title'])
    if not document.get('analysis_allowed'):raise ValueError('归档仅有目录或不足正文结构')
    document.update(publisher='36氪（转载APPSO）',published_at=None,collected_at=None,
        acquisition_method='lawful_local_archive',allow_model=False,
        integrity_status='TEXT_COMPLETE_ASSETS_PARTIAL',
        assets=[{'type':'unprovided_original_media','url':'','verified':False,
                 'reason':'本地公开文字归档未包含原始媒体，不声明原网页附件完整'}])
    document['metadata'].update(provider='lawful_local_archive',original_source_kind='official',
        content_storage_allowed=True,permission_state='USER_AUTHORIZED_LOCAL_STORAGE',
        permission_reason='用户此前本地公开研究资料；本次要求继续收集，仅供本地研究，不推断再分发权',
        live_direct_wechat_fetch=False,live_request_sent=False,privacy='local_only',
        reported_publication_date=record.get('published_at'),publication_time_precision='date_only',
        original_publisher_reported='APPSO',account_identity_verified=False,reprint_detected=True,
        archive_provenance={'evidence_path':str(evidence),'evidence_sha256':_sha(evidence.read_bytes()),
            'text_path':str(text_path),'file_sha256':_sha(raw),'normalized_text_sha256':_sha(text),
            'normalization':'UTF-8 text, universal newlines; matches original evidence manifest',
            'review_status':record.get('review_status'),'provided_archive_not_original_live_fulltext':True})
    return {'document':document,'provenance':copy.deepcopy(document['metadata']['archive_provenance']),
            'payload':{'document':document,'channel_id':'local_processing',
                       'processing_method':'lawful_local_archive','unbound_original_publisher':'APPSO'},
            'dedupe_key':'local-public-archive:'+_sha(expected)+':'+record['sha256'],
            'source_id':None,'network_requests':0}
