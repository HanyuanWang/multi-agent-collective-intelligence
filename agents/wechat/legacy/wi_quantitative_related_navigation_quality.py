"""Withdraw only reviewed, SHA-bound post-article navigation; no network or original edits."""
import json,re
from pathlib import Path
from urllib.parse import urlsplit,urljoin
from datetime import datetime,timezone
from bs4 import BeautifulSoup,Tag
import wi_db as db
import wi_quantitative_transport as qv
import wi_corpus_quality as cq
import wi_quantitative_fragment_quality as fq
from wi_industry_research import _paragraphs
from wi_quantitative_html_proof import _hidden_css_nodes,_dom_path
VERSION='reviewed-postarticle-related-dom-1.0'
DOM_REASON='PROVEN_POSTARTICLE_RELATED_DOM'
NATIVE_REASON='PROVEN_POSTARTICLE_NAVIGATION'
CONFIRMED={'PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED'}
def _read(path):
 p=Path(path).resolve()
 if not p.is_relative_to(qv.ROOT/'acceptance') or not p.is_file():raise ValueError('D acceptance file required')
 raw=p.read_bytes()
 return p,qv.sha(raw),json.loads(raw)
def _frozen_context(frozen,version):
 loc=frozen['evidence_location'];quote=frozen['original_evidence']
 if loc.get('article_version')!=frozen['article_version'] or version['content_hash']!=loc.get('article_content_hash') or qv.quality_source_digest(version['document'])!=loc.get('article_document_sha256'):raise ValueError('Frozen version/document digest mismatch')
 ps=[dict(id=str(p['id']),text=p['text'],kind=p.get('kind','p')) for p in _paragraphs(version['document'])]
 if len({p['id'] for p in ps})!=len(ps):raise ValueError('Ambiguous paragraph IDs')
 matches=[p for p in ps if p['id']==str(loc['paragraph_id'])]
 if len(matches)!=1:raise ValueError('Frozen paragraph not unique')
 p=matches[0];a,z=loc.get('character_start'),loc.get('character_end')
 if type(a) is not int or type(z) is not int or not 0<=a<z<=len(p['text']) or p['text'][a:z]!=quote or qv.sha(quote)!=loc.get('quote_sha256') or qv.sha(p['text'])!=loc.get('paragraph_sha256'):raise ValueError('Exact frozen quote/offset/SHA required')
 return p
def _one(root,selector):
 nodes=root.select(selector)
 if len(nodes)!=1:raise ValueError('Unique actual DOM selector required: '+selector)
 return nodes[0]
def _visible(node,hidden):
 return fq._visible_dom(node,hidden)
def _dom_geometry(soup,frozen,version):
 """Pure structural checks; production entry also requires real READ/200/body SHA."""
 p=_frozen_context(frozen,version);parts=urlsplit(frozen['source_url']);host=parts.hostname or '';quote=frozen['original_evidence']
 if host=='xmt.pub' and re.fullmatch(r'/index.php/read/\d+',parts.path):
  root=_one(soup,'div.xmt-short-detail');main=_one(root,'section.xmt-short-detail__body');related=_one(root,'section.xmt-short-detail__related[aria-label="相关短闻"]')
  head=_one(related,':scope > h2')
  if head.get_text(' ',strip=True)!='相关短闻（同信源优先）':raise ValueError('Actual same-container related label required')
  listing=_one(related,':scope > ul.xmt-short-detail__related-list')
  blocks=listing.find_all('li',recursive=False);hits=[x for x in blocks if x.get_text(' ',strip=True)==p['text']]
  if p['kind']!='li' or len(hits)!=1:raise ValueError('Frozen full li must equal one actual related card')
  target=hits[0];link=_one(target,':scope > a:not(.xmt-short-detail__related-share)');title=_one(link,'.xmt-short-detail__related-title')
  if link.find_parent('li') is not target or not title.get_text(' ',strip=True):raise ValueError('Actual related title/link required')
  rule='XMT_RELATED_CARD_LI'
 elif host=='latetalk.qiaomu.ai' and re.fullmatch(r'/ep/[a-zA-Z0-9-]+\.html',parts.path):
  root=_one(soup,'article.ep');main=_one(root,':scope > section.content-tabs');related=_one(root,':scope > section.related[aria-label="延伸阅读"]');head=_one(related,':scope > h2')
  if head.get_text(' ',strip=True)!='延伸阅读':raise ValueError('Actual extended-reading heading required')
  target=_one(related,':scope > div.rel-grid')
  if p['kind']!='p' or target.get_text(' ',strip=True)!=p['text']:raise ValueError('Frozen whole related-grid paragraph mismatch')
  cards=target.select(':scope > a.rel-item');hits=[x for x in cards if quote in _one(x,'.rel-title').get_text(' ',strip=True)]
  if len(hits)!=1:raise ValueError('One actual separate-episode title must contain exact quote')
  link=hits[0];title=_one(link,'.rel-title')
  if not re.match(r'No\.\s*\d+\s*·',_one(link,'.rel-meta').get_text(' ',strip=True)):raise ValueError('Related episode metadata missing')
  rule='LATETALK_EXTENDED_EPISODE_GRID'
 else:raise ValueError('Only exact supported public post-article templates admitted')
 if main.parent is not root or related.parent is not root:raise ValueError('Main and related must be direct siblings')
 siblings=[n for n in root.find_all(recursive=False) if isinstance(n,Tag)]
 if siblings.index(main)>=siblings.index(related) or main in related.parents or related in main.parents:raise ValueError('Related must follow disjoint actual author body')
 if len(main.get_text(' ',strip=True))<80 or quote in main.get_text(' ',strip=True):raise ValueError('Target overlaps or lacks actual distinct main body')
 if quote not in target.get_text(' ',strip=True):raise ValueError('Target quote absent from real public DOM')
 href=str(link.get('href',''));dest=urlsplit(urljoin(frozen['source_url'],href))
 if not href or dest.scheme not in ('http','https') or dest.hostname!=host or dest.username or dest.password:raise ValueError('Public same-host separate article href required')
 if qv.canonical(urljoin(frozen['source_url'],href))==qv.canonical(frozen['source_url']) or dest.path==parts.path:raise ValueError('Related link points to current author article')
 if host=='xmt.pub' and not re.fullmatch(r'/index.php/read/\d+',dest.path):raise ValueError('XMT target must be another read article')
 if host=='latetalk.qiaomu.ai' and not re.fullmatch(r'/ep/[a-zA-Z0-9-]+\.html',dest.path):raise ValueError('Related target must be another episode')
 hidden=_hidden_css_nodes(soup)
 for node in [root,main,related,head,target,link,title]:
  if not _visible(node,hidden):raise ValueError('Main/related/title must be visible public DOM')
 for node in [target,*target.descendants]:
  if isinstance(node,Tag):
   if node.name in ('script','style','template','noscript') or not _visible(node,hidden):raise ValueError('Hidden or executable related card not admitted')
 return dict(rule=rule,target_paragraph_id=p['id'],target_paragraph_kind=p['kind'],target_full_text_sha256=qv.sha(p['text']),exact_quote=quote,quote_start_in_frozen_paragraph=frozen['evidence_location']['character_start'],quote_end_in_frozen_paragraph=frozen['evidence_location']['character_end'],main_dom_path=_dom_path(main),main_html_sha256=qv.sha(str(main)),related_dom_path=_dom_path(related),related_html_sha256=qv.sha(str(related)),related_heading=head.get_text(' ',strip=True),target_dom_path=_dom_path(target),target_html_sha256=qv.sha(str(target)),target_text_sha256=qv.sha(target.get_text(' ',strip=True)),linked_other_article_url=urljoin(frozen['source_url'],href),main_and_related_disjoint=True,related_after_author_body=True,original_main_body_preserved=True)
def _parent(c,frozen,version,receipt_id):
 _frozen_context(frozen,version)
 parent=c.execute('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(receipt_id,)).fetchone()
 if not parent or parent['state']!='READ' or parent['http_status']!=200:raise ValueError('Actual immutable native READ/200 required')
 source=qv.source_for_packet(receipt_id)
 anchor=next((p for p in source.get('text','').split('\n\n') if p.strip()),None)
 if not anchor:raise ValueError('Actual native text anchor required')
 qv.validate_native_source(source,{'quote':anchor},conn=c)
 if qv.canonical(source['url'])!=qv.canonical(frozen['source_url']):raise ValueError('Actual parent URL mismatch')
 if parent['capture_mode']=='IMMUTABLE_PUBLIC_ARCHIVE' and (parent['original_article_id'],parent['original_article_version'],parent['original_content_hash'])!=(frozen['article_id'],frozen['article_version'],version['content_hash']):raise ValueError('Actual archived parent original version mismatch')
 return parent,source
def build_proof(c,review,frozen,version,receipt_id,mode):
 p=_frozen_context(frozen,version)
 if any(review.get(k)!=v for k,v in [('research_id',frozen['research_id']),('original_evidence',frozen['original_evidence']),('full_context',p['text']),('original_value',frozen['value']),('evidence_location',frozen['evidence_location']),('source_url',frozen['source_url'])]):raise ValueError('Reviewed complete frozen context mismatch')
 parent,source=_parent(c,frozen,version,receipt_id)
 if mode=='NATIVE_POSTARTICLE':
  proof=review.get('navigation_contamination_proof')
  if not proof or proof['source_receipt_id']!=receipt_id or source['raw_path']!=proof['source_raw_path'] or source['raw_sha256']!=proof['source_raw_sha256']:raise ValueError('Actual native navigation proof mismatch')
  text=source['text'];qv.validate_native_source(source,{'quote':review['original_evidence']},conn=c)
  end=text.index(proof['main_article_end_before']);boundary=text.index(proof['other_story_navigation_boundary']);target=text.index(review['original_evidence'])
  if not end<boundary<target or boundary!=proof['boundary_offset'] or target!=proof['polluted_quote_offset']:raise ValueError('Real native main end / unique related boundary / quote order required')
  checks=dict(rule=mode,main_end_offset=end,navigation_boundary_offset=boundary,polluted_quote_offset=target,actual_native_boundary=proof)
 elif mode=='POSTARTICLE_DOM':
  path=Path(parent['body_path']).resolve()
  if not path.is_relative_to(qv.ROOT/'runtime') or not path.is_file():raise ValueError('Actual D runtime parent body required')
  raw=path.read_bytes()
  if qv.sha(raw)!=parent['body_sha256']:raise ValueError('Original body SHA mismatch')
  checks=_dom_geometry(BeautifulSoup(raw,'html.parser'),frozen,version);checks.update(raw_body_path=str(path),raw_body_sha256=parent['body_sha256'])
 else:raise ValueError('Explicit native or dedicated DOM proof mode required')
 return dict(research_id=frozen['research_id'],proof_mode=mode,source_receipt_id=receipt_id,parent_http_status=parent['http_status'],parent_capture_mode=parent['capture_mode'],source_url=frozen['source_url'],source_article_id=frozen['article_id'],source_article_version=frozen['article_version'],source_content_hash=version['content_hash'],source_document_sha256=frozen['evidence_location']['article_document_sha256'],exact_quote=frozen['original_evidence'],checks=checks,no_network_requests=True,not_claiming_other_article_numeric_truth=True)
def _persisted(c,run_id,item):
 local=c.execute('SELECT * FROM qv_local_reviews WHERE run_id=%s AND research_id=%s ORDER BY created_at DESC,review_id DESC LIMIT 1',(run_id,item['research_id'])).fetchone()
 if not local or local['decision']!='INVALID_COMPOUND_EXTRACTION':raise ValueError('Actually persisted latest INVALID required')
 path,digest,transcript=_read(local['review_path'])
 if str(path)!=item.get('review_path') or digest!=item.get('review_file_sha256') or digest!=local['review_file_sha256']:raise ValueError('Manifest/persisted review file SHA/path mismatch')
 parent_path,parent_sha,batch=_read(transcript['parent_review_path'])
 if transcript.get('parent_review_sha256')!=parent_sha:raise ValueError('Persisted canonical parent batch SHA mismatch')
 candidates=[x for x in batch.get('reviews',[]) if x.get('research_id')==item['research_id']]
 if len(candidates)!=1:raise ValueError('Canonical parent review must be unique')
 base=candidates[0]
 fq._persisted(c,run_id,base,parent_path,parent_sha)
 if transcript!=dict(base,run_id=run_id,parent_review_path=str(parent_path),parent_review_sha256=parent_sha):raise ValueError('Actual canonical local transcript differs')
 return local,transcript
def withdraw(run_id,manifest_path,*,apply=False):
 path,digest,manifest=_read(manifest_path)
 items=manifest.get('items',[])
 if manifest.get('run_id')!=run_id or not 1<=len(items)<=100 or len({i['research_id'] for i in items})!=len(items):raise ValueError('Exact finite unique frozen run and ID set required')
 records=[];reasons={};checked=[]
 with db.connection() as c:
  if not apply:c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
  for item in sorted(items,key=lambda x:x['research_id']):
   rid=item['research_id'];local,review=_persisted(c,run_id,item)
   qi=c.execute('SELECT * FROM qv_items WHERE run_id=%s AND research_id=%s'+(' FOR UPDATE' if apply else ''),(run_id,rid)).fetchone()
   if not qi or qi['status']!='REVIEWED_NON_FACTUAL' or qi['reviewed_outcome']!='INVALID_COMPOUND_EXTRACTION' or qi['checkpoint'].get('local_review_id')!=local['review_id']:raise ValueError('Current frozen latest INVALID checkpoint required')
   fr=qi['source_snapshot']
   if qv.sha(qv.json_text(fr))!=local['original_snapshot_sha256']:raise ValueError('Current frozen snapshot SHA mismatch')
   claim=c.execute('SELECT * FROM rq_claims WHERE research_id=%s'+(' FOR UPDATE' if apply else ''),(rid,)).fetchone()
   if not claim or any(claim.get(k)!=fr.get(k) for k in ('observation_id','document_id','article_id','article_version','original_evidence','evidence_location','source_url')):raise ValueError('Current claim frozen source lineage mismatch')
   obs=c.execute('SELECT * FROM research_observations WHERE id=%s',(claim['observation_id'],)).fetchone();quantity=c.execute('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,)).fetchone();version=c.execute('SELECT document,content_hash FROM article_versions WHERE article_id=%s AND version=%s',(fr['article_id'],fr['article_version'])).fetchone();doc=c.execute('SELECT source_article_id,source_version,url FROM research_documents WHERE id=%s',(claim['document_id'],)).fetchone()
   if not obs or not quantity or not version or not doc or obs['document_id']!=claim['document_id'] or obs['quote']!=fr['original_evidence'] or str(obs['paragraph_id'])!=str(fr['evidence_location']['paragraph_id']) or (doc['source_article_id'],doc['source_version'],doc['url'])!=(fr['article_id'],fr['article_version'],fr['source_url']):raise ValueError('Complete immutable source / observation / document lineage required')
   if any(x['verification_status'] in CONFIRMED for x in [claim,obs,quantity]) or c.execute('SELECT id FROM rq_cases WHERE research_id=%s AND outcome=ANY(%s) AND created_at>=%s LIMIT 1',(rid,list(CONFIRMED),local['created_at'])).fetchone():raise ValueError('Later confirmed fact requires explicit resolution before removal')
   proof=build_proof(c,review,fr,version,item['source_receipt_id'],item['proof_mode'])
   if proof!=item.get('proof'):raise ValueError('Actual complete rederived proof differs from frozen manifest')
   reason=DOM_REASON if item['proof_mode']=='POSTARTICLE_DOM' else NATIVE_REASON
   for kind,table,row,key in [('OBSERVATION','research_observations',obs,obs['id']),('CLAIM','rq_claims',claim,rid),('QUANTITY','rq_quantities',quantity,rid)]:
    if fq._existing_archive(c,kind,key,row,reason):continue
    records.append(dict(record_type=kind,record_id=key,row=row,table=table));reasons[(kind,key)]=cq.verdict('REMOVED',reason,'原始公开响应及冻结完整上下文证明该数值来自作者正文后的其他文章链接，仅移出错链派生证据，保留正文和独立来源。'+local['reason'],proof=proof,local_review_id=local['review_id'],review_file_sha256=local['review_file_sha256'],original_snapshot_sha256=local['original_snapshot_sha256'],manifest_sha256=digest,original_article_retained=True,physical_delete=False)
   checked.append(dict(research_id=rid,proof_mode=item['proof_mode'],reason_code=reason,checks=proof,local_review_id=local['review_id']))
  if len({(r['record_type'],r['record_id']) for r in records})!=len(records):raise ValueError('Shared derived row requires explicit resolution')
  out=dict(run_id=run_id,rule_version=VERSION,apply=apply,manifest_path=str(path),manifest_sha256=digest,reviewed_navigation_claims=len(checked),eligible_derived_records=len(records),new_derived_records_removed=0,checked=checked,physical_rows_deleted=0,article_versions_modified=False,raw_sources_modified=False,external_sources_modified=False,cohort_denominator_unchanged=True,new_fact_confirmations=0,supplement_id=None)
  if not apply or not records:return out
  sid='qv-related-dom-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
  cq.review_supplement(records,lambda r:reasons[(r['record_type'],r['record_id'])],VERSION,sid)
  for rec in records:
   if not fq._existing_archive(c,rec['record_type'],rec['record_id'],rec['row'],reasons[(rec['record_type'],rec['record_id'])]['reason_code']):raise ValueError('Archive-first exact full-row removal did not persist')
  for z in checked:c.execute('UPDATE qv_items SET checkpoint=checkpoint||%s,updated_at=now() WHERE run_id=%s AND research_id=%s',(db.Jsonb(dict(formal_navigation_removed=True,corpus_run_id=sid,navigation_proof_mode=z['proof_mode'],navigation_manifest_sha256=digest,original_article_retained=True,physical_delete=False)),run_id,z['research_id']))
  out.update(supplement_id=sid,new_derived_records_removed=len(records));return out
