"""Withdraw proven generated summary fragments, preserving all source history.

No network calls. A page-wide AI label is never sufficient. Both a persisted
source-bound INVALID local review and its complete immutable section are required.
Default is a read-only preview; apply uses the existing archive-first corpus API.
"""
from __future__ import annotations
import argparse,json,re,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/".local-deps"),str(ROOT)]
import wi_db as db
import wi_corpus_quality as cq
import wi_quantitative_transport as qv
from wi_industry_research import _paragraphs
VERSION='generated-summary-fragment-1.0'
REASON='PROVEN_GENERATED_SUMMARY_FRAGMENT'
CONFIRMED=('PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED')
MARKER=re.compile(r'总结由\s+deepseek-ai/DeepSeek-V3\.2\s+生成')
LINK_ONLY=re.compile(r'(?:\[\[[^\n]+?\]\]\s*)?https?://[^\s]+(?:\s+https?://[^\s]+)*')

def _read(path):
    path=Path(path).resolve()
    if not path.is_relative_to(qv.ROOT/'acceptance') or not path.is_file():
        raise ValueError('Fragment evidence must exist inside D project acceptance')
    raw=path.read_bytes()
    return path,qv.sha(raw),json.loads(raw.decode('utf-8-sig'))

def _paragraph(p):
    return {'id':str(p['id']),'kind':p.get('kind','p'),'text':p['text']}

def validate_section(review,frozen,version):
    """Recompute the entire h2-to-next-h1/h2 section, never a caller substring."""
    proof=review.get('generation_section_binding') or {}
    location=frozen['evidence_location'];quote=frozen['original_evidence']
    if (proof.get('source_article_id'),proof.get('source_version'),proof.get('source_content_hash')) != (frozen['article_id'],frozen['article_version'],version['content_hash']):
        raise ValueError('Generated section immutable article/version binding mismatch')
    if version['content_hash']!=location['article_content_hash'] or qv.quality_source_digest(version['document'])!=location['article_document_sha256']:
        raise ValueError('Immutable original document/content SHA mismatch')
    if location.get('article_version')!=frozen['article_version']:
        raise ValueError('Frozen evidence version mismatch')
    paragraphs=[_paragraph(p) for p in _paragraphs(version['document'])]
    ids=[p['id'] for p in paragraphs]
    if len(ids)!=len(set(ids)):raise ValueError('Ambiguous duplicate paragraph IDs')
    heading=proof.get('section_heading') or {}
    if heading.get('kind')!='h2' or str(heading.get('id')) not in ids:
        raise ValueError('Explicit actual h2 section heading required')
    start=ids.index(str(heading['id']));end=start+1
    while end<len(paragraphs) and paragraphs[end]['kind'] not in ('h1','h2'):end+=1
    section=paragraphs[start:end]
    if section[0]!=heading or section!=proof.get('section_paragraphs') or [p['id'] for p in section]!=proof.get('section_paragraph_ids'):
        raise ValueError('Complete continuous section boundary/paragraph binding mismatch')
    if qv.sha(qv.json_text(section))!=proof.get('section_sha256'):
        raise ValueError('Full section SHA mismatch')
    marker_indexes=[i for i,p in enumerate(section) if MARKER.fullmatch(p['text'].strip())]
    if len(marker_indexes)!=1:raise ValueError('Exactly one explicit generated-summary marker required in target section')
    mi=marker_indexes[0]
    if section[mi]!=proof.get('generation_marker') or mi<=1:
        raise ValueError('Generated marker paragraph binding mismatch')
    links=section[mi+1:]
    if not links or links!=proof.get('closing_source_link_paragraphs') or not all(p['kind']=='p' and LINK_ONLY.fullmatch(p['text'].strip()) for p in links):
        raise ValueError('Full section must end with actual source links after its generation marker')
    target_index=proof.get('record_paragraph_index_in_section')
    if type(target_index) is not int or not 0<target_index<len(section) or target_index==mi:
        raise ValueError('Target must be summary body or proven closing link, never heading/marker')
    paragraph=section[target_index]
    if paragraph['id']!=str(location['paragraph_id']) or paragraph['kind']!='p' or proof.get('frozen_evidence_kind')!='p':
        raise ValueError('Target paragraph binding or type mismatch')
    link_only=target_index>mi
    if link_only:
        # The link title is not asserted to have been AI-generated. It is a
        # separately proven title-only extraction within this generated section.
        wiki=re.match(r'^\[\[([^\n]+?)\]\]\s+https?://',paragraph['text'])
        if proof.get('is_heading_or_link_only') is not True or paragraph not in links or not wiki or not (quote in wiki.group(1) or quote==paragraph['text']):
            raise ValueError('Only exact wiki-title text in proven closing source links is admitted')
    elif proof.get('is_heading_or_link_only') is not False:
        raise ValueError('Summary-body role flag mismatch')
    a,z=location.get('character_start'),location.get('character_end')
    if type(a) is not int or type(z) is not int or not 0<=a<z<=len(paragraph['text']) or paragraph['text'][a:z]!=quote:
        raise ValueError('Frozen target quote character range mismatch')
    if qv.sha(paragraph['text'])!=location['paragraph_sha256'] or qv.sha(quote)!=location['quote_sha256']:
        raise ValueError('Frozen quote/paragraph SHA mismatch')
    if review.get('full_context')!=paragraph['text'] or review.get('original_evidence')!=quote or review.get('evidence_location')!=location or review.get('original_value')!=frozen['value']:
        raise ValueError('Local review changed original evidence/context/value')
    return {'section_sha256':proof['section_sha256'],'heading_id':heading['id'],
      'section_paragraph_ids':proof['section_paragraph_ids'],'generation_marker_id':section[mi]['id'],
      'target_paragraph_id':paragraph['id'],'target_section_index':target_index,
      'fragment_role':'SOURCE_LINK_ONLY_IN_GENERATED_SECTION' if link_only else 'GENERATED_SUMMARY_BODY',
      'link_title_itself_proven_generated':False if link_only else None,
      'source_article_id':frozen['article_id'],'source_version':frozen['article_version'],
      'source_content_hash':version['content_hash'],'document_sha256':location['article_document_sha256']}

def _persisted(c,run_id,review,batch_path,batch_sha):
    rid=review['research_id']
    local=c.execute('SELECT * FROM qv_local_reviews WHERE run_id=%s AND research_id=%s ORDER BY created_at DESC,review_id DESC LIMIT 1',(run_id,rid)).fetchone()
    if not local or local['decision']!='INVALID_COMPOUND_EXTRACTION':
        raise ValueError('An actually persisted INVALID local review is required: '+rid)
    path,digest,transcript=_read(local['review_path'])
    if digest!=local['review_file_sha256']:raise ValueError('Persisted local transcript SHA mismatch')
    if Path(transcript.get('parent_review_path','')).resolve()!=batch_path or transcript.get('parent_review_sha256')!=batch_sha:
        raise ValueError('Persisted local transcript parent batch SHA/path mismatch')
    expected={**review,'run_id':run_id,'parent_review_path':str(batch_path),'parent_review_sha256':batch_sha}
    if transcript!=expected:raise ValueError('Original batch and persisted local transcript differ')
    for key in ('run_id','research_id','decision','reason','original_value','corrected_value','original_evidence','full_context','evidence_location'):
        if local.get(key)!=transcript.get(key):raise ValueError('Persisted local review fields mismatch: '+key)
    return local

def _existing_archive(c,kind,key,row,reason_code=REASON):
    state=c.execute('SELECT * FROM corpus_record_state WHERE record_type=%s AND record_id=%s',(kind,key)).fetchone()
    if not state or state['quality_status']!='REMOVED':return False
    if state['reason_code']!=reason_code:raise ValueError('Existing different withdrawal requires explicit resolution')
    archive=c.execute('SELECT * FROM corpus_record_archive WHERE decision_id=%s AND record_type=%s AND record_id=%s',(state['decision_id'],kind,key)).fetchone()
    if not archive or archive['record_sha256']!=cq.sha(row) or archive['full_row']!=json.loads(cq.canonical(row)):
        raise ValueError('Existing withdrawal lacks exact full-row archive')
    p=Path(archive['snapshot_path']).resolve()
    if not p.is_relative_to(cq.ROOT/'acceptance') or not p.is_file():raise ValueError('Existing archive snapshot missing')
    run=c.execute('SELECT snapshot_sha256 FROM corpus_quality_runs WHERE run_id=(SELECT run_id FROM corpus_review_items WHERE decision_id=%s)',(state['decision_id'],)).fetchone()
    if not run or qv.sha(p.read_bytes())!=run['snapshot_sha256']:raise ValueError('Existing archive snapshot SHA mismatch')
    found=False
    for line in p.read_text('utf-8').splitlines():
        rec=json.loads(line)
        if rec['record_type']==kind and rec['record_id']==key and rec['row']==archive['full_row']:found=True
    if not found:raise ValueError('Full row absent from archive snapshot')
    return True

def _prepare(c,run_id,path,batch_sha,batch,lock=False):
    if batch.get('run_id')!=run_id:raise ValueError('Frozen run mismatch')
    reviews=batch.get('reviews',[])
    if not 1<=len(reviews)<=1000 or len({r['research_id'] for r in reviews})!=len(reviews):
        raise ValueError('Finite nonempty unique fragment review batch required')
    prepared=[]
    for review in sorted(reviews,key=lambda r:r['research_id']):
        rid=review['research_id']
        if review.get('decision')!='INVALID_COMPOUND_EXTRACTION' or review.get('run_id')!=run_id:
            raise ValueError('Fragment requires exact source-bound INVALID decision')
        claim=c.execute('SELECT * FROM rq_claims WHERE research_id=%s'+(' FOR UPDATE' if lock else ''),(rid,)).fetchone()
        item=c.execute('SELECT * FROM qv_items WHERE run_id=%s AND research_id=%s',(run_id,rid)).fetchone()
        if not claim or not item:raise ValueError('Claim not in original frozen run')
        local=_persisted(c,run_id,review,path,batch_sha)
        frozen=item['source_snapshot']
        if local['original_snapshot_sha256']!=qv.sha(qv.json_text(frozen)):
            raise ValueError('Persisted review original snapshot SHA mismatch')
        if item['status']!='REVIEWED_NON_FACTUAL' or item['reviewed_outcome']!='INVALID_COMPOUND_EXTRACTION' or item['checkpoint'].get('local_review_id')!=local['review_id']:
            raise ValueError('Frozen item no longer bound to persisted INVALID review')
        if any(claim.get(k)!=frozen.get(k) for k in ('observation_id','document_id','article_id','article_version','original_evidence','evidence_location','source_url')):
            raise ValueError('Current claim differs from frozen source binding')
        obs=c.execute('SELECT * FROM research_observations WHERE id=%s',(claim['observation_id'],)).fetchone()
        quant=c.execute('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,)).fetchone()
        version=c.execute('SELECT document,content_hash FROM article_versions WHERE article_id=%s AND version=%s',(frozen['article_id'],frozen['article_version'])).fetchone()
        doc=c.execute('SELECT source_article_id,source_version,url FROM research_documents WHERE id=%s',(claim['document_id'],)).fetchone()
        if not obs or not quant or not version or not doc:raise ValueError('Complete derived/source lineage required')
        if obs['document_id']!=claim['document_id'] or obs['quote']!=frozen['original_evidence'] or str(obs['paragraph_id'])!=str(frozen['evidence_location']['paragraph_id']):
            raise ValueError('Observation not bound to frozen original paragraph')
        if (doc['source_article_id'],doc['source_version'],doc['url'])!=(frozen['article_id'],frozen['article_version'],frozen['source_url']):
            raise ValueError('Research document source lineage mismatch')
        if claim['verification_status'] in CONFIRMED or quant['verification_status'] in CONFIRMED or obs['verification_status'] in CONFIRMED:
            raise ValueError('Later confirmed fact needs explicit human resolution')
        if c.execute('SELECT id FROM rq_cases WHERE research_id=%s AND outcome=ANY(%s) AND created_at>=%s LIMIT 1',(rid,list(CONFIRMED),local['created_at'])).fetchone():
            raise ValueError('Later PRIMARY/independent case conflicts with fragment withdrawal')
        checks=validate_section(review,frozen,version)
        records=[]
        for kind,table,row,key in [('OBSERVATION','research_observations',obs,obs['id']),('CLAIM','rq_claims',claim,rid),('QUANTITY','rq_quantities',quant,rid)]:
            if not _existing_archive(c,kind,key,row):records.append({'record_type':kind,'record_id':key,'row':row,'table':table})
        prepared.append({'research_id':rid,'local_review':local,'checks':checks,'records':records})
    return prepared

def withdraw_proven_generated_fragments(run_id,review_batch_path,*,apply=False):
    path,batch_sha,batch=_read(review_batch_path)
    with db.connection() as c:
        if not apply:c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        prepared=_prepare(c,run_id,path,batch_sha,batch,lock=apply)
        records=[r for p in prepared for r in p['records']]
        keys=[(r['record_type'],r['record_id']) for r in records]
        if len(keys)!=len(set(keys)):raise ValueError('Shared derived record requires explicit multi-claim resolution')
        result={'run_id':run_id,'rule_version':VERSION,'apply':apply,'review_batch_path':str(path),'review_batch_sha256':batch_sha,'reviewed_fragment_claims':len(prepared),'validated_local_review_ids':[p['local_review']['review_id'] for p in prepared],'new_derived_records_removed':0,'eligible_derived_records':len(records),'supplement_id':None,'physical_rows_deleted':0,'article_versions_modified':False,'external_sources_modified':False,'cohort_denominator_unchanged':True,'new_fact_confirmations':0,'research_ids':[p['research_id'] for p in prepared]}
        if not apply or not records:return result
        reasons={}
        for p in prepared:
            local=p['local_review']
            for r in p['records']:
                reasons[(r['record_type'],r['record_id'])]=cq.verdict('REMOVED',REASON,('已核对完整小节边界及已导入原文审阅：本条仅为该节收尾来源链接的标题，不是原始正文；没有认定标题本身由AI生成。' if p['checks']['fragment_role']=='SOURCE_LINK_ONLY_IN_GENERATED_SECTION' else '已核对完整小节边界及已导入原文审阅：本条来自明确生成的摘要片段，不能作为被引原作者或独立事实证据。')+local['reason'],local_review_id=local['review_id'],review_file_sha256=local['review_file_sha256'],review_batch_sha256=batch_sha,original_snapshot_sha256=local['original_snapshot_sha256'],generation_section=p['checks'],physical_delete=False,original_article_retained=True,independent_external_sources_retained=True)
        sid='qv-generated-fragment-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        # Claim row locks remain held: the importer also locks each claim before
        # adding a case. The existing corpus API writes archives before membership.
        cq.review_supplement(records,lambda r:reasons[(r['record_type'],r['record_id'])],VERSION,sid)
        for p in prepared:
            rid=p['research_id']
            for r in p['records']:
                if not _existing_archive(c,r['record_type'],r['record_id'],r['row']):raise ValueError('Archive-first removal did not persist')
            c.execute("UPDATE qv_items SET checkpoint=checkpoint||%s,updated_at=now() WHERE run_id=%s AND research_id=%s",(db.Jsonb({'formal_generated_fragment_removed':True,'fragment_corpus_run_id':sid,'fragment_review_batch_sha256':batch_sha,'article_retained':True,'external_fact_confirmed':False}),run_id,rid))
        result.update(supplement_id=sid,new_derived_records_removed=len(records))
        return result

def main():
    p=argparse.ArgumentParser();p.add_argument('--run-id',required=True);p.add_argument('--review-batch',required=True);p.add_argument('--apply',action='store_true');p.add_argument('--output');a=p.parse_args()
    result=withdraw_proven_generated_fragments(a.run_id,a.review_batch,apply=a.apply)
    if a.output:
        target=Path(a.output).resolve()
        if not target.is_relative_to(qv.ROOT/'acceptance'):raise ValueError('Receipt must remain in D acceptance')
        with target.open('x',encoding='utf-8') as f:json.dump(result,f,ensure_ascii=False,indent=2)
    print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':main()

# A separate proof path: an AI reading-assistant sidebar is not a DeepSeek h2
# section and must never be admitted by fabricating generation_section_binding.
SIDEBAR_VERSION='ai-reading-assistant-sidebar-1.0'
SIDEBAR_REASON='PROVEN_AI_READING_ASSISTANT_SIDEBAR'

def _visible_dom(node,css_hidden):
    from bs4 import Tag
    for tag in [node,*node.parents]:
        if not isinstance(tag,Tag):continue
        if tag.name in ('script','style','template','noscript') or id(tag) in css_hidden:return False
        if tag.has_attr('hidden') or tag.has_attr('inert') or str(tag.get('aria-hidden','')).lower() in ('true','1'):return False
        if re.search(r'(?:display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\D|$))',str(tag.get('style','')),re.I):return False
    return True

def validate_ai_sidebar(c,review,frozen,version,proof):
    """Bind an actual native READ/body and exact public AI/sidebar DOM to quote."""
    from bs4 import BeautifulSoup
    from wi_quantitative_html_proof import _hidden_css_nodes,_dom_path
    if proof!=review.get('generated_sidebar_raw_DOM_proof') or proof.get('research_id')!=review['research_id'] or proof.get('exact_quote')!=frozen['original_evidence']:
        raise ValueError('AI-sidebar manifest/review/frozen quote binding mismatch')
    if proof.get('selector') not in ('#newsaiinvestor','.newsaiinvestor') or proof.get('outside_author_main_body') is not True:
        raise ValueError('Only explicit proven Pedaily AI-assistant sidebar selector is admitted')
    parent=c.execute('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(proof.get('source_receipt_id'),)).fetchone()
    if not parent or parent['state']!='READ' or parent['http_status']!=200:raise ValueError('Sidebar requires actual completed native READ/200 parent')
    source=qv.source_for_packet(parent['receipt_id'])
    # The old native parser may correctly omit the AI sidebar. Verify its
    # unchanged full-source proof with an actual native text fragment, then
    # locate the target separately in the SHA-bound raw DOM below.
    anchor=next((p for p in source.get('text','').split('\n\n') if p.strip()),None)
    if not anchor:raise ValueError('Native parent has no actual source text')
    qv.validate_native_source(source,{'quote':anchor},conn=c)
    if qv.canonical(source['url'])!=qv.canonical(frozen['source_url']):raise ValueError('Sidebar parent URL mismatch')
    if parent['capture_mode']=='IMMUTABLE_PUBLIC_ARCHIVE' and (parent['original_article_id'],parent['original_article_version'],parent['original_content_hash'])!=(frozen['article_id'],frozen['article_version'],version['content_hash']):
        raise ValueError('Sidebar parent immutable original version mismatch')
    raw_path=Path(proof.get('raw_body_path','')).resolve()
    if not raw_path.is_relative_to(qv.ROOT/'runtime') or raw_path!=Path(parent['body_path']).resolve():raise ValueError('Sidebar original body path mismatch')
    raw=raw_path.read_bytes()
    if qv.sha(raw)!=parent['body_sha256'] or qv.sha(raw)!=proof.get('raw_body_sha256'):
        raise ValueError('Sidebar raw body SHA mismatch')
    location=frozen['evidence_location'];quote=frozen['original_evidence']
    if location.get('article_version')!=frozen['article_version'] or version['content_hash']!=location['article_content_hash'] or qv.quality_source_digest(version['document'])!=location['article_document_sha256']:
        raise ValueError('Sidebar immutable document/version SHA mismatch')
    paragraphs=[_paragraph(p) for p in _paragraphs(version['document'])];ids=[p['id'] for p in paragraphs]
    if len(ids)!=len(set(ids)) or str(location['paragraph_id']) not in ids:raise ValueError('Sidebar frozen paragraph missing/ambiguous')
    index=ids.index(str(location['paragraph_id']));paragraph=paragraphs[index]
    a,z=location.get('character_start'),location.get('character_end')
    if type(a) is not int or type(z) is not int or not 0<=a<z<=len(paragraph['text']) or paragraph['text'][a:z]!=quote or qv.sha(quote)!=location['quote_sha256'] or qv.sha(paragraph['text'])!=location['paragraph_sha256']:
        raise ValueError('Sidebar frozen quote paragraph/offset/SHA mismatch')
    if any(review.get(k)!=v for k,v in [('original_evidence',quote),('full_context',paragraph['text']),('original_value',frozen['value']),('evidence_location',location)]):
        raise ValueError('Sidebar review original context/value mismatch')
    soup=BeautifulSoup(raw,'html.parser');nodes=soup.select(proof['selector'])
    if len(nodes)!=1:raise ValueError('Unique actual AI sidebar DOM required')
    node=nodes[0]
    if node.get('id')!='newsaiinvestor' or 'newsaiinvestor' not in node.get('class',[]):raise ValueError('Sidebar actual ID/class mismatch')
    if qv.sha(str(node))!=proof.get('selected_html_sha256'):raise ValueError('Sidebar selected DOM SHA mismatch')
    text=node.get_text(' ',strip=True)
    if qv.sha(text)!=proof.get('selected_text_sha256'):raise ValueError('Sidebar selected text SHA mismatch')
    css_hidden=_hidden_css_nodes(soup);labels=node.select('.newsai .h-title');summaries=node.select('.newsai .txt');mains=soup.select('#news-content.news-content')
    if len(labels)!=1 or len(summaries)!=1 or len(mains)!=1:raise ValueError('Distinct actual author main body and AI label/summary required')
    label,summary,main=labels[0],summaries[0],mains[0]
    if not all(_visible_dom(n,css_hidden) for n in (node,label,summary,main)):raise ValueError('Sidebar label/summary must be visible static public DOM')
    label_text=label.get_text(' ',strip=True)
    if proof.get('visible_generation_label')!='AI 阅读助手' or 'AI阅读助手' not in re.sub(r'\s+','',label_text) or 'AI Assistant' not in label_text:
        raise ValueError('Actual same-container AI reading-assistant label required')
    if node is main or main in node.parents or node in main.parents or len(main.get_text(' ',strip=True))<80:
        raise ValueError('AI sidebar overlaps author main body')
    offset=proof.get('quote_start_in_selected_text')
    if type(offset) is not int or offset<0 or text[offset:offset+len(quote)]!=quote or quote not in summary.get_text(' ',strip=True):
        raise ValueError('Sidebar actual DOM quote offset mismatch')
    if paragraph['kind']!='p' or summary.get_text(' ',strip=True)!=paragraph['text'] or index<1 or re.sub(r'\s+','',paragraphs[index-1]['text'])!=re.sub(r'\s+','',label_text) or paragraphs[index-1]['kind']!='h3':
        raise ValueError('Frozen target is not the actual AI sidebar paragraph under its same label')
    return {'fragment_role':'AI_READING_ASSISTANT_SIDEBAR','source_receipt_id':parent['receipt_id'],'capture_mode':parent['capture_mode'],'source_url':source['url'],'raw_body_path':str(raw_path),'raw_body_sha256':parent['body_sha256'],'selector':proof['selector'],'selected_html_sha256':proof['selected_html_sha256'],'selected_text_sha256':proof['selected_text_sha256'],'sidebar_dom_path':_dom_path(node),'author_main_dom_path':_dom_path(main),'author_main_html_sha256':qv.sha(str(main)),'quote_start_in_selected_text':offset,'target_paragraph_id':paragraph['id'],'source_article_id':frozen['article_id'],'source_version':frozen['article_version'],'document_sha256':location['article_document_sha256'],'author_main_body_preserved':True,'not_claiming_specific_AI_model_identity':True}

def withdraw_proven_ai_sidebars(run_id,review_batch_path,dom_proofs_path,*,apply=False):
    path,batch_sha,batch=_read(review_batch_path);proof_path,proof_sha,manifest=_read(dom_proofs_path)
    if batch.get('run_id')!=run_id or manifest.get('run_id')!=run_id:raise ValueError('Sidebar frozen run mismatch')
    all_reviews=batch.get('reviews',[]);reviews=[r for r in all_reviews if r.get('decision')=='INVALID_COMPOUND_EXTRACTION'];proofs=manifest.get('proofs',[])
    if not 1<=len(reviews)<=1000 or len({r['research_id'] for r in all_reviews})!=len(all_reviews) or len({p['research_id'] for p in proofs})!=len(proofs) or {r['research_id'] for r in reviews}!={p['research_id'] for p in proofs}:
        raise ValueError('Exact finite unique INVALID/sidebar-proof ID set required; other decisions are retained')
    by_id={p['research_id']:p for p in proofs};records=[];reasons={};checked=[]
    with db.connection() as c:
        if not apply:c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        for review in sorted(reviews,key=lambda r:r['research_id']):
            rid=review['research_id']
            if review.get('run_id')!=run_id:raise ValueError('Sidebar local review run mismatch')
            claim=c.execute('SELECT * FROM rq_claims WHERE research_id=%s'+(' FOR UPDATE' if apply else ''),(rid,)).fetchone();item=c.execute('SELECT * FROM qv_items WHERE run_id=%s AND research_id=%s',(run_id,rid)).fetchone()
            if not claim or not item:raise ValueError('Sidebar claim not in frozen run')
            local=_persisted(c,run_id,review,path,batch_sha);frozen=item['source_snapshot']
            if local['original_snapshot_sha256']!=qv.sha(qv.json_text(frozen)) or item['status']!='REVIEWED_NON_FACTUAL' or item['reviewed_outcome']!='INVALID_COMPOUND_EXTRACTION' or item['checkpoint'].get('local_review_id')!=local['review_id']:
                raise ValueError('Sidebar persisted INVALID snapshot/checkpoint mismatch')
            if any(claim.get(k)!=frozen.get(k) for k in ('observation_id','document_id','article_id','article_version','original_evidence','evidence_location','source_url')):raise ValueError('Sidebar current claim source binding changed')
            obs=c.execute('SELECT * FROM research_observations WHERE id=%s',(claim['observation_id'],)).fetchone();quant=c.execute('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,)).fetchone();version=c.execute('SELECT document,content_hash FROM article_versions WHERE article_id=%s AND version=%s',(frozen['article_id'],frozen['article_version'])).fetchone();doc=c.execute('SELECT source_article_id,source_version,url FROM research_documents WHERE id=%s',(claim['document_id'],)).fetchone()
            if not obs or not quant or not version or not doc:raise ValueError('Sidebar complete lineage required')
            if obs['document_id']!=claim['document_id'] or obs['quote']!=frozen['original_evidence'] or str(obs['paragraph_id'])!=str(frozen['evidence_location']['paragraph_id']) or (doc['source_article_id'],doc['source_version'],doc['url'])!=(frozen['article_id'],frozen['article_version'],frozen['source_url']):raise ValueError('Sidebar observation/research source lineage mismatch')
            if any(r['verification_status'] in CONFIRMED for r in (claim,quant,obs)):raise ValueError('Later confirmed fact needs explicit human resolution')
            if c.execute('SELECT id FROM rq_cases WHERE research_id=%s AND outcome=ANY(%s) AND created_at>=%s LIMIT 1',(rid,list(CONFIRMED),local['created_at'])).fetchone():raise ValueError('Later PRIMARY/independent case conflicts with AI-sidebar withdrawal')
            checks=validate_ai_sidebar(c,review,frozen,version,by_id[rid]);checked.append({'research_id':rid,'checks':checks,'local_review_id':local['review_id']})
            for kind,table,row,key in [('OBSERVATION','research_observations',obs,obs['id']),('CLAIM','rq_claims',claim,rid),('QUANTITY','rq_quantities',quant,rid)]:
                if _existing_archive(c,kind,key,row,SIDEBAR_REASON):continue
                rec={'record_type':kind,'record_id':key,'row':row,'table':table};records.append(rec);reasons[(kind,key)]=cq.verdict('REMOVED',SIDEBAR_REASON,'真实原HTML与冻结版本逐段证明：该条位于AI阅读助手侧栏，并非作者正文；只撤出这条派生证据，不判数字必假，也不移除正文或独立外部披露。'+local['reason'],local_review_id=local['review_id'],review_file_sha256=local['review_file_sha256'],review_batch_sha256=batch_sha,dom_proofs_sha256=proof_sha,original_snapshot_sha256=local['original_snapshot_sha256'],sidebar=checks,physical_delete=False,original_article_retained=True,independent_external_sources_retained=True)
        if len({(r['record_type'],r['record_id']) for r in records})!=len(records):raise ValueError('Shared sidebar derived record requires explicit resolution')
        result={'run_id':run_id,'rule_version':SIDEBAR_VERSION,'apply':apply,'review_batch_sha256':batch_sha,'dom_proofs_path':str(proof_path),'dom_proofs_sha256':proof_sha,'reviewed_sidebar_claims':len(checked),'non_INVALID_reviews_skipped':len(all_reviews)-len(reviews),'eligible_derived_records':len(records),'new_derived_records_removed':0,'supplement_id':None,'physical_rows_deleted':0,'article_versions_modified':False,'external_sources_modified':False,'cohort_denominator_unchanged':True,'new_fact_confirmations':0,'checked':checked}
        if not apply or not records:return result
        sid='qv-ai-sidebar-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        cq.review_supplement(records,lambda r:reasons[(r['record_type'],r['record_id'])],SIDEBAR_VERSION,sid)
        for r in records:
            if not _existing_archive(c,r['record_type'],r['record_id'],r['row'],SIDEBAR_REASON):raise ValueError('Sidebar archive-first removal did not persist')
        for p in checked:c.execute('UPDATE qv_items SET checkpoint=checkpoint||%s,updated_at=now() WHERE run_id=%s AND research_id=%s',(db.Jsonb({'formal_ai_sidebar_removed':True,'sidebar_corpus_run_id':sid,'sidebar_dom_proofs_sha256':proof_sha,'article_retained':True,'external_fact_confirmed':False}),run_id,p['research_id']))
        result.update(supplement_id=sid,new_derived_records_removed=len(records));return result


# Explicit, same-card AI analysis is a third proof type. A card's editorial
# lead and headline never inherit the generation label of its later analysis.
CARD_VERSION='explicit-ai-reading-card-1.0'
CARD_REASON='PROVEN_AI_READING_CARD_FRAGMENT'
CARD_LABEL='AI 解读'
CARD_FOOTER='本内容由 AI 生成，仅供参考，请注意甄别'

def _card_original(c,frozen,version,receipt_id):
    from bs4 import BeautifulSoup
    from urllib.parse import urlsplit
    parent=c.execute('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(receipt_id,)).fetchone()
    if not parent or parent['state']!='READ' or parent['http_status']!=200:
        raise ValueError('AI card requires actual unchanged native READ/200 parent')
    source=qv.source_for_packet(receipt_id)
    anchor=next((p for p in source.get('text','').split('\n\n') if p.strip()),None)
    if not anchor:raise ValueError('AI card native parent has no source text')
    qv.validate_native_source(source,{'quote':anchor},conn=c)
    if qv.canonical(source['url'])!=qv.canonical(frozen['source_url']):raise ValueError('AI card parent URL mismatch')
    parts=urlsplit(source['url'])
    if parts.hostname!='aicxd.com' or not re.fullmatch(r'/ai-hot/daily/\d{4}-\d{2}-\d{2}/?',parts.path):
        raise ValueError('AI card requires the actual supported daily-card source')
    if parent['capture_mode']=='IMMUTABLE_PUBLIC_ARCHIVE' and (parent['original_article_id'],parent['original_article_version'],parent['original_content_hash'])!=(frozen['article_id'],frozen['article_version'],version['content_hash']):
        raise ValueError('AI card parent immutable original version mismatch')
    raw_path=Path(parent['body_path']).resolve()
    if not raw_path.is_relative_to(qv.ROOT/'runtime') or not raw_path.is_file():raise ValueError('AI card actual original body path required')
    raw=raw_path.read_bytes()
    if qv.sha(raw)!=parent['body_sha256']:raise ValueError('AI card actual raw body SHA mismatch')
    loc=frozen['evidence_location']
    if loc.get('article_version')!=frozen['article_version'] or version['content_hash']!=loc['article_content_hash'] or qv.quality_source_digest(version['document'])!=loc['article_document_sha256']:
        raise ValueError('AI card immutable document/version SHA mismatch')
    return parent,raw_path,BeautifulSoup(raw,'html.parser')

def _card_hidden_css_nodes(soup):
    """Do not confuse a hidden browser disclosure arrow with hidden source text."""
    from wi_quantitative_html_proof import _HIDE_CSS
    hidden=set()
    for style in soup.find_all('style'):
        css=re.sub(r'/\*.*?\*/','',style.get_text(),flags=re.S)
        for selectors,declarations in re.findall(r'([^{}]+)\{([^{}]*)\}',css):
            if not _HIDE_CSS.search(declarations):continue
            for selector in selectors.split(','):
                selector=selector.strip()
                # This sole pseudo-element is the browser's disclosure glyph,
                # not a DOM text node. All unknown concealment still fails shut.
                if re.fullmatch(r'\.a-badge(?:\[data-v-[0-9a-f]+\])?::-webkit-details-marker',selector):continue
                if selector.startswith('@'):raise ValueError('Unsupported AI-card CSS concealment rule')
                try:nodes=soup.select(selector)
                except Exception as exc:raise ValueError('Unsupported AI-card CSS concealment selector') from exc
                hidden.update(id(x) for x in nodes)
    return hidden

def _card_dom_paragraphs(soup,heading_text):
    from bs4 import Tag
    from wi_quantitative_html_proof import _hidden_css_nodes,_dom_path
    def kids(n):return [x for x in n.children if isinstance(x,Tag)]
    def one(n,selector):
        found=n.select(selector)
        if len(found)!=1:raise ValueError('AI card unique exact DOM selector required: '+selector)
        return found[0]
    heads=[h for h in soup.select('div.art > h4.a-title') if h.get_text(' ',strip=True)==heading_text]
    if len(heads)!=1:raise ValueError('AI card actual unique h4 heading required')
    head=heads[0];card=head.parent
    if card.find_parent('div',class_='art') is not None:raise ValueError('AI card cannot be nested across card boundaries')
    meta=one(card,':scope > div.a-meta');lead=one(card,':scope > p.a-body');foot=one(card,':scope > div.a-foot')
    details=one(foot,':scope > details.a-read');link=one(foot,':scope > a.a-link')
    label=one(details,':scope > summary.a-badge');analysis=one(details,':scope > div.an.a-an');marker=one(analysis,':scope > p.an-mark')
    if kids(card)!=[head,meta,lead,foot] or kids(foot)!=[details,link] or kids(details)!=[label,analysis] or kids(analysis)[-1] is not marker:
        raise ValueError('AI card full raw DOM structure/boundary mismatch')
    if label.get_text(' ',strip=True)!=CARD_LABEL or marker.get_text(' ',strip=True)!=CARD_FOOTER:
        raise ValueError('AI card same-container explicit AI label/footer required')
    if link.get_text(' ',strip=True)!='原文 ↗' or not re.match(r'^https?://',str(link.get('href',''))):raise ValueError('AI card actual closing original source link required')
    nodes=[(head,'h4'),(meta,'p'),(lead,'p'),(label,'p')]
    body=kids(analysis)[:-1]
    if not body:raise ValueError('AI card has no explicit generated body')
    for node in body:
        if node.name=='p':nodes.append((node,'p'))
        elif node.name=='ul' and kids(node) and all(n.name=='li' for n in kids(node)):
            nodes.extend((n,'li') for n in kids(node))
        else:raise ValueError('AI card unknown analysis block cannot be inferred')
    nodes.extend([(marker,'p'),(link,'p')])
    hidden=_card_hidden_css_nodes(soup)
    if any(not _visible_dom(n,hidden) for n in [card,head,meta,lead,foot,details,label,analysis,marker,link,*[n for n,k in nodes]]):
        raise ValueError('AI card generation evidence must be static public DOM, not hidden/fake')
    # Disallow hidden descendants, embedded headings, and duplicate labels even
    # when an outer get_text() would otherwise look like the frozen paragraph.
    for node,kind in nodes:
        if any(not _visible_dom(n,hidden) for n in node.find_all(True)) or node.find(['h1','h2','h3','h4','h5','h6','p','ul','ol','li','details','summary']):
            raise ValueError('AI card nested/hidden content or cross-section marker rejected')
    if len(card.find_all('h4'))!=1 or len(card.select('summary.a-badge'))!=1 or len(card.select('p.an-mark'))!=1:
        raise ValueError('AI card duplicate generation markers or headings rejected')
    values=[{'kind':kind,'text':n.get_text(' ',strip=True)} for n,kind in nodes]
    if any(not p['text'] for p in values):raise ValueError('AI card empty structural paragraph rejected')
    return card,values,_dom_path(card)

def _card_next_section_navigation(card,extra,next_heading):
    """Prove the sole raw column number preceding a next h3; never drop text."""
    from bs4 import Tag
    from wi_quantitative_html_proof import _dom_path
    if len(extra)!=1 or extra[0]['kind']!='p' or not re.fullmatch(r'\d{2}',extra[0]['text']) or not next_heading or next_heading['kind']!='h3':
        raise ValueError('AI card unknown between-card paragraph cannot be omitted')
    section=card.parent
    if section.name!='section' or 'sec' not in section.get('class',[]):raise ValueError('AI card next navigation requires actual containing section')
    cards=section.find_all('div',class_='art',recursive=False)
    if not cards or cards[-1] is not card:raise ValueError('AI card navigation cannot bridge another card')
    siblings=[x for x in section.next_siblings if isinstance(x,Tag)]
    if not siblings or siblings[0].name!='section' or 'sec' not in siblings[0].get('class',[]):raise ValueError('AI card next section raw boundary missing')
    following=siblings[0];headers=following.select(':scope > div.s-head')
    if len(headers)!=1:raise ValueError('AI card unique next section header required')
    header=headers[0];numbers=header.select(':scope > span.s-no');heads=header.select(':scope > h3.s-zh')
    if len(numbers)!=1 or len(heads)!=1 or numbers[0].get_text(' ',strip=True)!=extra[0]['text'] or heads[0].get_text(' ',strip=True)!=next_heading['text']:
        raise ValueError('AI card next frozen section number/heading does not match actual raw DOM')
    # The header itself is static-public and outside this card; it remains in
    # the immutable whole-boundary proof but never becomes AI analysis text.
    hidden=_card_hidden_css_nodes(card.find_parent('html') or card)
    if not all(_visible_dom(n,hidden) for n in (header,numbers[0],heads[0])):raise ValueError('AI card next navigation proof is hidden')
    return {'paragraphs':extra,'next_heading':next_heading,'number_dom_path':_dom_path(numbers[0]),'number_html_sha256':qv.sha(str(numbers[0])),'next_section_header_dom_path':_dom_path(header),'next_section_header_html_sha256':qv.sha(str(header)),'preserved_outside_AI_card':True}

def build_ai_reading_card_proof(c,frozen,version,receipt_id):
    """Read-only deterministic proof builder; it does not review or persist facts."""
    parent,path,soup=_card_original(c,frozen,version,receipt_id)
    ps=[_paragraph(p) for p in _paragraphs(version['document'])];ids=[p['id'] for p in ps]
    loc=frozen['evidence_location'];quote=frozen['original_evidence']
    if len(ids)!=len(set(ids)) or str(loc['paragraph_id']) not in ids:raise ValueError('AI card frozen paragraph missing/ambiguous')
    ti=ids.index(str(loc['paragraph_id']));starts=[i for i in range(ti+1) if ps[i]['kind'] in ('h1','h2','h3','h4')]
    if not starts or ps[starts[-1]]['kind']!='h4':raise ValueError('AI card target needs exact frozen h4 card heading')
    start=starts[-1];end=start+1
    while end<len(ps) and ps[end]['kind'] not in ('h1','h2','h3','h4'):end+=1
    section=ps[start:end]
    if ti-start<4:raise ValueError('Target is outside explicit AI analysis: headline, source, lead and label are retained')
    card,actual,dom_path=_card_dom_paragraphs(soup,section[0]['text'])
    boundary_section=section;navigation=None
    if len(section)!=len(actual):
        if len(section)<=len(actual):raise ValueError('AI card entire raw card differs from full immutable boundary')
        navigation=_card_next_section_navigation(card,section[len(actual):],ps[end] if end<len(ps) else None)
        section=section[:len(actual)]
    if [{k:p[k] for k in ('kind','text')} for p in section]!=actual:
        raise ValueError('AI card entire raw card differs from full immutable h4-to-next-heading boundary')
    index=ti-start
    if not 4<=index<len(section)-2 or section[index]['kind'] not in ('p','li'):
        raise ValueError('Target is outside explicit AI analysis: headline, lead, label, footer and links are retained')
    a,z=loc.get('character_start'),loc.get('character_end');target=section[index]
    if type(a) is not int or type(z) is not int or not 0<=a<z<=len(target['text']) or target['text'][a:z]!=quote or qv.sha(quote)!=loc['quote_sha256'] or qv.sha(target['text'])!=loc['paragraph_sha256']:
        raise ValueError('AI card frozen quote/paragraph offset/SHA mismatch')
    # Use ordered raw paragraph lengths, rather than the first matching quote;
    # a repeated number in the preserved lead must never supply target coords.
    text=card.get_text(' ',strip=True);joined=' '.join(p['text'] for p in section)
    if text!=joined:raise ValueError('AI card full visible text/order differs from raw structural paragraphs')
    offset=sum(len(p['text'])+1 for p in section[:index])+a
    if text[offset:offset+len(quote)]!=quote:raise ValueError('AI card raw exact quote position mismatch')
    result={'research_id':frozen['research_id'],'exact_quote':quote,'source_receipt_id':parent['receipt_id'],'raw_body_path':str(path),'raw_body_sha256':parent['body_sha256'],'source_article_id':frozen['article_id'],'source_version':frozen['article_version'],'source_content_hash':version['content_hash'],'source_document_sha256':loc['article_document_sha256'],'card_dom_path':dom_path,'card_html_sha256':qv.sha(str(card)),'card_text_sha256':qv.sha(text),'card_heading':section[0],'card_paragraphs':section,'card_paragraph_ids':[p['id'] for p in section],'card_sha256':qv.sha(qv.json_text(section)),'next_boundary_paragraph':ps[end] if end<len(ps) else None,'generation_label':section[3],'generation_footer':section[-2],'closing_source_link':section[-1],'record_paragraph_index_in_card':index,'quote_start_in_card_text':offset}
    if navigation:result.update(inter_card_navigation=navigation,full_h4_to_next_heading_paragraphs=boundary_section,full_h4_to_next_heading_sha256=qv.sha(qv.json_text(boundary_section)))
    return result

def validate_ai_reading_card(c,review,frozen,version,proof):
    if proof!=review.get('generated_ai_reading_card_proof') or proof.get('research_id')!=review['research_id']:
        raise ValueError('AI card manifest and embedded persisted review proof mismatch')
    actual=build_ai_reading_card_proof(c,frozen,version,proof.get('source_receipt_id'))
    if proof!=actual:raise ValueError('AI card raw/frozen/parent/whole-boundary proof mismatch')
    if any(review.get(k)!=v for k,v in [('original_evidence',frozen['original_evidence']),('full_context',actual['card_paragraphs'][actual['record_paragraph_index_in_card']]['text']),('original_value',frozen['value']),('evidence_location',frozen['evidence_location'])]):
        raise ValueError('AI card local review original evidence/value/context mismatch')
    return {**actual,'fragment_role':'EXPLICIT_AI_READING_CARD_BODY','headline_and_non_AI_lead_retained':True,'not_claiming_specific_AI_model_identity':True,'not_asserting_numeric_world_claim_false':True}


def withdraw_proven_ai_reading_cards(run_id,review_batch_path,card_proofs_path,*,apply=False):
    """Withdraw only frozen, persisted-invalid quantities inside explicit AI cards."""
    path,batch_sha,batch=_read(review_batch_path);proof_path,proof_sha,manifest=_read(card_proofs_path)
    if batch.get('run_id')!=run_id or manifest.get('run_id')!=run_id:raise ValueError('AI card frozen run mismatch')
    all_reviews=batch.get('reviews',[]);reviews=[r for r in all_reviews if r.get('decision')=='INVALID_COMPOUND_EXTRACTION'];proofs=manifest.get('proofs',[])
    if not 1<=len(reviews)<=1000 or len({r['research_id'] for r in all_reviews})!=len(all_reviews) or len({p['research_id'] for p in proofs})!=len(proofs) or {r['research_id'] for r in reviews}!={p['research_id'] for p in proofs}:
        raise ValueError('Exact finite unique INVALID/AI-card-proof ID set required; other decisions retained')
    by_id={p['research_id']:p for p in proofs};records=[];reasons={};checked=[]
    with db.connection() as c:
        if not apply:c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        for review in sorted(reviews,key=lambda r:r['research_id']):
            rid=review['research_id']
            if review.get('run_id')!=run_id:raise ValueError('AI card local review run mismatch')
            claim=c.execute('SELECT * FROM rq_claims WHERE research_id=%s'+(' FOR UPDATE' if apply else ''),(rid,)).fetchone();item=c.execute('SELECT * FROM qv_items WHERE run_id=%s AND research_id=%s',(run_id,rid)).fetchone()
            if not claim or not item:raise ValueError('AI card claim not in frozen run')
            local=_persisted(c,run_id,review,path,batch_sha);frozen=item['source_snapshot']
            if local['original_snapshot_sha256']!=qv.sha(qv.json_text(frozen)) or item['status']!='REVIEWED_NON_FACTUAL' or item['reviewed_outcome']!='INVALID_COMPOUND_EXTRACTION' or item['checkpoint'].get('local_review_id')!=local['review_id']:
                raise ValueError('AI card persisted INVALID snapshot/checkpoint mismatch')
            if any(claim.get(k)!=frozen.get(k) for k in ('observation_id','document_id','article_id','article_version','original_evidence','evidence_location','source_url')):raise ValueError('AI card current claim source binding changed')
            obs=c.execute('SELECT * FROM research_observations WHERE id=%s',(claim['observation_id'],)).fetchone();quant=c.execute('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,)).fetchone();version=c.execute('SELECT document,content_hash FROM article_versions WHERE article_id=%s AND version=%s',(frozen['article_id'],frozen['article_version'])).fetchone();doc=c.execute('SELECT source_article_id,source_version,url FROM research_documents WHERE id=%s',(claim['document_id'],)).fetchone()
            if not obs or not quant or not version or not doc:raise ValueError('AI card complete source lineage required')
            if obs['document_id']!=claim['document_id'] or obs['quote']!=frozen['original_evidence'] or str(obs['paragraph_id'])!=str(frozen['evidence_location']['paragraph_id']) or (doc['source_article_id'],doc['source_version'],doc['url'])!=(frozen['article_id'],frozen['article_version'],frozen['source_url']):raise ValueError('AI card observation/research source lineage mismatch')
            if any(r['verification_status'] in CONFIRMED for r in (claim,quant,obs)):raise ValueError('Later confirmed fact needs explicit human resolution')
            if c.execute('SELECT id FROM rq_cases WHERE research_id=%s AND outcome=ANY(%s) AND created_at>=%s LIMIT 1',(rid,list(CONFIRMED),local['created_at'])).fetchone():raise ValueError('Later PRIMARY/independent case conflicts with AI-card withdrawal')
            checks=validate_ai_reading_card(c,review,frozen,version,by_id[rid]);checked.append({'research_id':rid,'checks':checks,'local_review_id':local['review_id']})
            for kind,table,row,key in [('OBSERVATION','research_observations',obs,obs['id']),('CLAIM','rq_claims',claim,rid),('QUANTITY','rq_quantities',quant,rid)]:
                if _existing_archive(c,kind,key,row,CARD_REASON):continue
                records.append({'record_type':kind,'record_id':key,'row':row,'table':table})
                reasons[(kind,key)]=cq.verdict('REMOVED',CARD_REASON,'真实原HTML、完整h4卡片边界与冻结段落证明：本条在同卡明确AI解读标记和AI生成页脚之间；仅撤下该生成片段的派生记录，保留标题、非AI导语、原文和独立外部来源，不据此断言数字世界真值必假。'+local['reason'],local_review_id=local['review_id'],review_file_sha256=local['review_file_sha256'],review_batch_sha256=batch_sha,card_proofs_sha256=proof_sha,original_snapshot_sha256=local['original_snapshot_sha256'],ai_card=checks,physical_delete=False,original_article_retained=True,independent_external_sources_retained=True)
        if len({(r['record_type'],r['record_id']) for r in records})!=len(records):raise ValueError('Shared AI-card derived record needs explicit resolution')
        result={'run_id':run_id,'rule_version':CARD_VERSION,'apply':apply,'review_batch_sha256':batch_sha,'card_proofs_path':str(proof_path),'card_proofs_sha256':proof_sha,'reviewed_ai_card_claims':len(checked),'non_INVALID_reviews_skipped':len(all_reviews)-len(reviews),'eligible_derived_records':len(records),'new_derived_records_removed':0,'supplement_id':None,'physical_rows_deleted':0,'article_versions_modified':False,'external_sources_modified':False,'cohort_denominator_unchanged':True,'new_fact_confirmations':0,'checked':checked}
        if not apply or not records:return result
        sid='qv-ai-card-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        cq.review_supplement(records,lambda r:reasons[(r['record_type'],r['record_id'])],CARD_VERSION,sid)
        for r in records:
            if not _existing_archive(c,r['record_type'],r['record_id'],r['row'],CARD_REASON):raise ValueError('AI card archive-first removal did not persist')
        for p in checked:c.execute('UPDATE qv_items SET checkpoint=checkpoint||%s,updated_at=now() WHERE run_id=%s AND research_id=%s',(db.Jsonb({'formal_ai_reading_card_removed':True,'ai_card_corpus_run_id':sid,'ai_card_proofs_sha256':proof_sha,'article_retained':True,'external_fact_confirmed':False}),run_id,p['research_id']))
        result.update(supplement_id=sid,new_derived_records_removed=len(records));return result


# A fourth independent proof type: a model-tagged article summary. This is
# deliberately not inferred from a page-wide AI notice or the other three rules.
MODEL_SUMMARY_VERSION='model-tagged-article-summary-1.0'
MODEL_SUMMARY_REASON='PROVEN_MODEL_TAGGED_ARTICLE_SUMMARY'


def _model_summary_original(c,frozen,version,receipt_id):
    from bs4 import BeautifulSoup
    from urllib.parse import urlsplit
    parent=c.execute('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(receipt_id,)).fetchone()
    if not parent or parent['state']!='READ' or parent['http_status']!=200:
        raise ValueError('Model summary requires unchanged native READ/200 parent')
    source=qv.source_for_packet(receipt_id)
    anchor=next((p for p in source.get('text','').split('\n\n') if p.strip()),None)
    if not anchor:raise ValueError('Model summary native parent has no source text')
    qv.validate_native_source(source,{'quote':anchor},conn=c)
    if qv.canonical(source['url'])!=qv.canonical(frozen['source_url']):raise ValueError('Model summary parent URL mismatch')
    parts=urlsplit(source['url'])
    if parts.hostname!='www.xuexiaigc.com' or not parts.path.startswith(('/aigcnews/','/gptgpts/')):
        raise ValueError('Model summary requires the actual supported article source')
    if parent['capture_mode']=='IMMUTABLE_PUBLIC_ARCHIVE' and (parent['original_article_id'],parent['original_article_version'],parent['original_content_hash'])!=(frozen['article_id'],frozen['article_version'],version['content_hash']):
        raise ValueError('Model summary parent immutable version mismatch')
    raw_path=Path(parent['body_path']).resolve()
    if not raw_path.is_relative_to(qv.ROOT/'runtime') or not raw_path.is_file():raise ValueError('Model summary original body path required')
    raw=raw_path.read_bytes()
    if qv.sha(raw)!=parent['body_sha256']:raise ValueError('Model summary actual body SHA mismatch')
    loc=frozen['evidence_location']
    if loc.get('article_version')!=frozen['article_version'] or version['content_hash']!=loc['article_content_hash'] or qv.quality_source_digest(version['document'])!=loc['article_document_sha256']:
        raise ValueError('Model summary immutable document/version SHA mismatch')
    return parent,raw_path,BeautifulSoup(raw,'html.parser')


def _model_summary_dom(soup):
    """Require complete same-container h2 boundaries and explicit model metadata."""
    from bs4 import Tag
    from wi_quantitative_html_proof import _hidden_css_nodes
    roots=soup.select('.panel-body.single')
    if len(roots)!=1:raise ValueError('Model summary unique actual article container required')
    root=roots[0]
    # Full block sequence, not a text substring. A malformed public img wrapper
    # is preserved by html.parser; it does not authorize guessing absent text.
    blocks=[n for n in root.find_all(['h1','h2','h3','h4','h5','h6','p','li','blockquote','table']) if n.get_text(' ',strip=True) and not any(a.name in ('p','li','blockquote','table') for a in n.parents if a is not root and root in a.parents)]
    heads=[(i,n) for i,n in enumerate(blocks) if n.name=='h2' and n.get_text(' ',strip=True)=='文章摘要']
    if len(heads)!=1:raise ValueError('Model summary unique actual h2 summary heading required')
    start,head=heads[0];end=start+1
    while end<len(blocks) and blocks[end].name not in ('h1','h2'):end+=1
    section=blocks[start:end]
    if len(section)!=3 or [n.name for n in section]!=['h2','p','p'] or not re.match(r'^【关\s*键\s*词】',section[1].get_text(' ',strip=True)):
        raise ValueError('Model summary complete raw heading/keywords/body boundary required')
    if end+1>=len(blocks) or blocks[end].name!='h2' or blocks[end].get_text(' ',strip=True)!='原文和模型' or blocks[end+1].name!='p':
        raise ValueError('Model summary next actual h2 and metadata paragraph required')
    next_head,meta=blocks[end:end+2];body=section[-1]
    metadata=meta.get_text(' ',strip=True)
    match=re.fullmatch(r'【原文链接】\s*阅读原文\s*\[\s*\d+字\s*\|\s*\d+分钟\s*\]\s*【原文作者】\s*(.+?)\s*【摘要模型】\s*([A-Za-z0-9][A-Za-z0-9._/-]*)\s*【摘要评分】\s*[★☆]{5}',metadata)
    if not match:raise ValueError('Model summary explicit complete model attribution metadata required')
    author,model=match.groups();links=meta.find_all('a');labels=meta.find_all('strong')
    if [n.get_text(' ',strip=True) for n in labels]!=['【原文链接】','【原文作者】','【摘要模型】','【摘要评分】'] or len(links)!=3 or [n.get_text(' ',strip=True) for n in links]!=['阅读原文',author,model]:
        raise ValueError('Model summary actual original/author/model anchors required')
    if not re.match(r'^https?://',str(links[0].get('href',''))) or not re.match(r'^https?://',str(links[2].get('href',''))):
        raise ValueError('Model summary public source and model links required')
    # No model marker borrowed from outside this metadata or from another page.
    if '【摘要模型】' in head.get_text(' ',strip=True) or '【摘要模型】' in body.get_text(' ',strip=True):
        raise ValueError('Model summary model attribution is ambiguous')
    hidden=_hidden_css_nodes(soup)
    for node in [root,*section,next_head,meta,*links,*labels]:
        if not _visible_dom(node,hidden) or any(not _visible_dom(n,hidden) for n in node.descendants if isinstance(n,Tag)):
            raise ValueError('Model summary generation evidence must be visible static DOM')
    return section,next_head,meta,author,model,str(links[0]['href'])


def build_model_tagged_article_summary_proof(c,frozen,version,receipt_id):
    """Read-only recomputation; does not claim any quantity true or fetch links."""
    from wi_quantitative_html_proof import _dom_path
    parent,raw_path,soup=_model_summary_original(c,frozen,version,receipt_id)
    nodes,next_head,meta,author,model,original_link=_model_summary_dom(soup)
    ps=[_paragraph(p) for p in _paragraphs(version['document'])];ids=[p['id'] for p in ps];loc=frozen['evidence_location'];quote=frozen['original_evidence']
    if len(ids)!=len(set(ids)) or str(loc.get('paragraph_id')) not in ids:raise ValueError('Model summary frozen paragraph missing or ambiguous')
    index=ids.index(str(loc['paragraph_id']));start=index
    while start>=0 and ps[start]['kind'] not in ('h1','h2'):start-=1
    if start<0 or ps[start]['kind']!='h2' or ps[start]['text']!='文章摘要':raise ValueError('Target outside model-tagged summary body')
    end=start+1
    while end<len(ps) and ps[end]['kind'] not in ('h1','h2'):end+=1
    section=ps[start:end]
    if [(p['kind'],p['text']) for p in section]!=[(n.name,n.get_text(' ',strip=True)) for n in nodes]:
        raise ValueError('Model summary entire raw/frozen section boundary differs')
    if index!=end-1 or len(section)!=3:raise ValueError('Target outside model-tagged summary body')
    if end+1>=len(ps) or (ps[end]['kind'],ps[end]['text'])!=(next_head.name,next_head.get_text(' ',strip=True)) or (ps[end+1]['kind'],ps[end+1]['text'])!=(meta.name,meta.get_text(' ',strip=True)):
        raise ValueError('Model summary full next heading/metadata frozen binding mismatch')
    p=ps[index];a,z=loc.get('character_start'),loc.get('character_end')
    if type(a) is not int or type(z) is not int or not 0<=a<z<=len(p['text']) or p['text'][a:z]!=quote or qv.sha(p['text'])!=loc['paragraph_sha256'] or qv.sha(quote)!=loc['quote_sha256']:
        raise ValueError('Model summary frozen quote offset/SHA mismatch')
    body=nodes[-1]
    return {'research_id':frozen['research_id'],'proof_type':'MODEL_TAGGED_ARTICLE_SUMMARY_REQUIRES_DEDICATED_VALIDATOR','source_receipt_id':parent['receipt_id'],'actual_native_state':parent['state'],'actual_http_status':parent['http_status'],'actual_capture_mode':parent['capture_mode'],'source_url':frozen['source_url'],'raw_body_path':str(raw_path),'raw_body_sha256':parent['body_sha256'],'source_article_id':frozen['article_id'],'source_version':frozen['article_version'],'source_content_hash':version['content_hash'],'source_document_sha256':loc['article_document_sha256'],'whole_summary_section_paragraphs':section,'whole_summary_section_ids':[p['id'] for p in section],'whole_summary_section_sha256':qv.sha(qv.json_text(section)),'next_section_heading':ps[end],'model_metadata_paragraph':ps[end+1],'declared_summary_model':model,'claimed_original_publisher':author,'actual_original_article_link':original_link,'summary_target_dom_path':_dom_path(body),'summary_target_html_sha256':qv.sha(str(body)),'summary_target_text_sha256':qv.sha(body.get_text(' ',strip=True)),'metadata_dom_path':_dom_path(meta),'metadata_html_sha256':qv.sha(str(meta)),'metadata_text_sha256':qv.sha(meta.get_text(' ',strip=True)),'summary_heading_dom_path':_dom_path(nodes[0]),'summary_heading_html_sha256':qv.sha(str(nodes[0])),'next_heading_dom_path':_dom_path(next_head),'next_heading_html_sha256':qv.sha(str(next_head)),'quote_start_in_summary':a,'quote_end_in_summary':z,'exact_quote':quote,'all_claims_in_frozen_summary_p5_only':p['id']=='p5','article_metadata_original_link_and_external_first_party_evidence_retained':True,'no_WeChat_network_requests':True,'formal_withdrawal_not_run':True}


def validate_model_tagged_article_summary(c,review,frozen,version,proof):
    if proof!=review.get('model_tagged_summary_binding') or proof.get('research_id')!=review['research_id']:
        raise ValueError('Model summary manifest/review binding mismatch')
    actual=build_model_tagged_article_summary_proof(c,frozen,version,proof.get('source_receipt_id'))
    if proof!=actual:raise ValueError('Model summary actual raw/frozen/parent/whole-boundary proof mismatch')
    body=actual['whole_summary_section_paragraphs'][-1]['text']
    if any(review.get(k)!=v for k,v in [('original_evidence',frozen['original_evidence']),('full_context',body),('original_value',frozen['value']),('evidence_location',frozen['evidence_location'])]):
        raise ValueError('Model summary local original evidence/value/context mismatch')
    return {**actual,'fragment_role':'MODEL_TAGGED_ARTICLE_SUMMARY_BODY','not_asserting_numeric_world_claim_false':True,'original_link_author_and_model_metadata_retained':True}

def withdraw_proven_model_tagged_article_summaries(run_id,review_batch_path,summary_proofs_path,*,apply=False):
    """Withdraw only frozen, persisted-invalid quantities inside explicit Model summarys."""
    path,batch_sha,batch=_read(review_batch_path);proof_path,proof_sha,manifest=_read(summary_proofs_path)
    if batch.get('run_id')!=run_id or manifest.get('run_id')!=run_id:raise ValueError('Model summary frozen run mismatch')
    all_reviews=batch.get('reviews',[]);reviews=[r for r in all_reviews if r.get('decision')=='INVALID_COMPOUND_EXTRACTION'];proofs=manifest.get('proofs',[])
    if not 1<=len(reviews)<=1000 or len({r['research_id'] for r in all_reviews})!=len(all_reviews) or len({p['research_id'] for p in proofs})!=len(proofs) or {r['research_id'] for r in reviews}!={p['research_id'] for p in proofs}:
        raise ValueError('Exact finite unique INVALID/model-summary-proof ID set required; other decisions retained')
    by_id={p['research_id']:p for p in proofs};records=[];reasons={};checked=[]
    with db.connection() as c:
        if not apply:c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        for review in sorted(reviews,key=lambda r:r['research_id']):
            rid=review['research_id']
            if review.get('run_id')!=run_id:raise ValueError('Model summary local review run mismatch')
            claim=c.execute('SELECT * FROM rq_claims WHERE research_id=%s'+(' FOR UPDATE' if apply else ''),(rid,)).fetchone();item=c.execute('SELECT * FROM qv_items WHERE run_id=%s AND research_id=%s',(run_id,rid)).fetchone()
            if not claim or not item:raise ValueError('Model summary claim not in frozen run')
            local=_persisted(c,run_id,review,path,batch_sha);frozen=item['source_snapshot']
            if local['original_snapshot_sha256']!=qv.sha(qv.json_text(frozen)) or item['status']!='REVIEWED_NON_FACTUAL' or item['reviewed_outcome']!='INVALID_COMPOUND_EXTRACTION' or item['checkpoint'].get('local_review_id')!=local['review_id']:
                raise ValueError('Model summary persisted INVALID snapshot/checkpoint mismatch')
            if any(claim.get(k)!=frozen.get(k) for k in ('observation_id','document_id','article_id','article_version','original_evidence','evidence_location','source_url')):raise ValueError('Model summary current claim source binding changed')
            obs=c.execute('SELECT * FROM research_observations WHERE id=%s',(claim['observation_id'],)).fetchone();quant=c.execute('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,)).fetchone();version=c.execute('SELECT document,content_hash FROM article_versions WHERE article_id=%s AND version=%s',(frozen['article_id'],frozen['article_version'])).fetchone();doc=c.execute('SELECT source_article_id,source_version,url FROM research_documents WHERE id=%s',(claim['document_id'],)).fetchone()
            if not obs or not quant or not version or not doc:raise ValueError('Model summary complete source lineage required')
            if obs['document_id']!=claim['document_id'] or obs['quote']!=frozen['original_evidence'] or str(obs['paragraph_id'])!=str(frozen['evidence_location']['paragraph_id']) or (doc['source_article_id'],doc['source_version'],doc['url'])!=(frozen['article_id'],frozen['article_version'],frozen['source_url']):raise ValueError('Model summary observation/research source lineage mismatch')
            if any(r['verification_status'] in CONFIRMED for r in (claim,quant,obs)):raise ValueError('Later confirmed fact needs explicit human resolution')
            if c.execute('SELECT id FROM rq_cases WHERE research_id=%s AND outcome=ANY(%s) AND created_at>=%s LIMIT 1',(rid,list(CONFIRMED),local['created_at'])).fetchone():raise ValueError('Later PRIMARY/independent case conflicts with model-summary withdrawal')
            checks=validate_model_tagged_article_summary(c,review,frozen,version,by_id[rid]);checked.append({'research_id':rid,'checks':checks,'local_review_id':local['review_id']})
            for kind,table,row,key in [('OBSERVATION','research_observations',obs,obs['id']),('CLAIM','rq_claims',claim,rid),('QUANTITY','rq_quantities',quant,rid)]:
                if _existing_archive(c,kind,key,row,MODEL_SUMMARY_REASON):continue
                records.append({'record_type':kind,'record_id':key,'row':row,'table':table})
                reasons[(kind,key)]=cq.verdict('REMOVED',MODEL_SUMMARY_REASON,'真实原HTML、完整文章摘要h2边界、原文和模型署名与冻结段落证明：本条仅来自明确摘要模型生成的摘要正文；只撤下对应派生记录，保留文章、原文链接、作者和模型署名及独立外部来源，不据此认定数字世界真值必假。'+local['reason'],local_review_id=local['review_id'],review_file_sha256=local['review_file_sha256'],review_batch_sha256=batch_sha,summary_proofs_sha256=proof_sha,original_snapshot_sha256=local['original_snapshot_sha256'],model_tagged_summary=checks,physical_delete=False,original_article_retained=True,independent_external_sources_retained=True)
        if len({(r['record_type'],r['record_id']) for r in records})!=len(records):raise ValueError('Shared model-summary derived record needs explicit resolution')
        result={'run_id':run_id,'rule_version':MODEL_SUMMARY_VERSION,'apply':apply,'review_batch_sha256':batch_sha,'summary_proofs_path':str(proof_path),'summary_proofs_sha256':proof_sha,'reviewed_model_summary_claims':len(checked),'non_INVALID_reviews_skipped':len(all_reviews)-len(reviews),'eligible_derived_records':len(records),'new_derived_records_removed':0,'supplement_id':None,'physical_rows_deleted':0,'article_versions_modified':False,'external_sources_modified':False,'cohort_denominator_unchanged':True,'new_fact_confirmations':0,'checked':checked}
        if not apply or not records:return result
        sid='qv-model-summary-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        cq.review_supplement(records,lambda r:reasons[(r['record_type'],r['record_id'])],MODEL_SUMMARY_VERSION,sid)
        for r in records:
            if not _existing_archive(c,r['record_type'],r['record_id'],r['row'],MODEL_SUMMARY_REASON):raise ValueError('Model summary archive-first removal did not persist')
        for p in checked:c.execute('UPDATE qv_items SET checkpoint=checkpoint||%s,updated_at=now() WHERE run_id=%s AND research_id=%s',(db.Jsonb({'formal_model_tagged_summary_removed':True,'model_summary_corpus_run_id':sid,'ai_summary_proofs_sha256':proof_sha,'article_retained':True,'external_fact_confirmed':False}),run_id,p['research_id']))
        result.update(supplement_id=sid,new_derived_records_removed=len(records));return result
