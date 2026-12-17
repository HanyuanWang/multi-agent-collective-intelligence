"""One-level public embedded-document recovery, preserving article identity.

Only a viewer with no readable body and exactly one explicit PDF document is
eligible. Attachments in an otherwise readable article are never substituted
for its body. Requests obey the existing budget, host holds and robots policy.
"""
from __future__ import annotations
import copy,hashlib,json,re
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit

import wi_db as db
from wi_acquisition import fetch_public,import_file,canonical_url,public_receipt_url,MAX_BYTES

ELIGIBILITY_VERSION='article-eligibility-1.1'


def article_eligibility(document):
    """Classify genre, not whether an organization or topic is relevant.

    A complete PDF or a long <article> wrapper can be a securities filing or
    product directory. Exclusions require several explicit body signals and
    literal saved quotes. Unknown is retained and is never a relevance veto.
    This function performs no IO, modifies no document, and uses no host lists.
    """
    texts=[str(p.get('text','')) for p in document.get('paragraphs',[]) if p.get('text')]
    markdown=str(document.get('markdown') or '')
    if not texts and markdown:texts=[part for part in re.split(r'\n\s*\n',markdown) if part.strip()]
    text='\n'.join(texts);compact=re.sub(r'\s+','',text);front=re.sub(r'\s+','','\n'.join(texts[:40]))
    def quotes(patterns,limit=5):
        selected=[]
        for pattern in patterns:
            found=next((part for part in texts if re.search(pattern,part,re.I)),None)
            if found and found not in selected:selected.append(found)
        return selected[:limit]
    def result(eligible,kind,reason,evidence,record_type=None):
        return {'article_eligible':eligible,'eligible':eligible,'kind':kind,'record_type':record_type or kind,
                'reason':reason,'evidence_quotes':evidence,'reviewer_version':ELIGIBILITY_VERSION}
    if not text.strip():return result(None,'UNKNOWN','没有足够的实际正文判断文档类型；保留链接和待核状态',[])

    # Split PDF cover lines are normalized only for matching. Every quoted
    # fragment returned below remains byte-for-byte part of the saved text.
    bond_cover=bool(re.search(r'(?:公司债券|企业债券|债务融资工具).{0,30}募集说明书',front))
    offering=bool(re.search(r'面向(?:专业|合格)投资者公开发行|非公开发行|债券发行总额|发行金额|债券简称|债券代码',front))
    fiduciary=bool(re.search(r'主承销商|受托管理人|簿记管理人|信用评级机构|本期债券信用等级',front))
    legal_commitment=bool(re.search(r'发行人(?:及其全体.{0,30})?(?:承诺|董事)|本募集说明书|受托管理协议|债券持有人会议规则',compact[:10000]))
    front_news=next((part for part in texts[:5] if re.search(r'记者|本报讯|\breported by\b|\bReuters\b',part,re.I)),None)
    if bond_cover and offering and fiduciary and legal_commitment and not front_news:
        return result(False,'NON_TARGET_DISCLOSURE',
            '正文为证券/债券发行募集披露文件，保留作独立研究与核验资料；不计单篇公众号/媒体文章，不自动抽取为VC融资',
            quotes([r'公司债券|企业债券|债务融资工具',r'专业投资者|合格投资者|发行金额',r'主承销商|受托管理人|簿记管理人',r'本募集|发行人承诺']),
            'REGULATORY_FILING')

    # A project portfolio/profile has repeated catalogue tables and an explicit
    # self-promotion/installation identity. A news report mentioning one repo
    # or a benchmark table alone is not a project landing page.
    cells=sum(p.get('kind') in ('td','th') for p in document.get('paragraphs',[]))
    table_stars=sum(bool(re.fullmatch(r'\s*Stars?\s*',part,re.I)) for part in texts)
    self_profile=bool(re.search(r'公众号\s*/\s*(?:抖音|视频号)|(?:my|our)\s+(?:open[- ]source\s+)?projects|项目组合|个人主页',text,re.I))
    profile_header=bool(re.search(r'\boverview\b|\bprofile\b|个人主页|项目总览|产品总览',str(document.get('title','')),re.I))
    catalogue_sections=sum(bool(re.search(pattern,text,re.I)) for pattern in
        (r'工具箱|toolkit',r'教程\s*[·/]|tutorials?',r'最近在做|recent projects',r'项目\s*\n|projects?'))
    if cells>=12 and table_stars>=2 and self_profile and catalogue_sections>=2 and profile_header:
        return result(False,'PRODUCT_LANDING',
            '正文为开发者/产品项目组合入口，含多组Stars目录、个人渠道和安装/工具导航；资料仍保留，不将项目入口计作单篇文章',
            quotes([r'公众号\s*/|my projects|our projects|项目组合|个人主页',r'工具箱|toolkit',r'最近在做|recent projects',r'教程\s*[·/]|tutorials?',r'装上|安装|install']),
            'PRODUCT_LANDING')

    # Dated launch stories and ordinary interviews remain articles even when
    # they contain a demo link. Missing date alone never excludes a document.
    reportage=quotes([r'记者|本报讯|报道|完成.{0,24}[A-F种子天使].{0,8}轮.{0,12}融资|正式发布|今日发布|今日宣布|\bannounc(?:ed|es)\b|\blaunched\b|\breported\b'],2)
    if reportage:return result(True,'ARTICLE','正文存在具体报道/发布叙述；不因未知日期或包含产品链接排除',reportage)
    cta_patterns=(r'免费试用|立即试用|try for free|start free',r'预约演示|book a demo|request a demo',r'立即购买|buy now',r'开始使用|get started')
    cta=[pattern for pattern in cta_patterns if re.search(pattern,text,re.I)]
    commercial=bool(re.search(r'定价|价格套餐|订阅套餐|\bpricing\b|\bplans\b',text,re.I))
    if len(cta)>=2 and commercial and len(texts)<=25:
        return result(False,'PRODUCT_LANDING','正文为定价与多项购买/试用操作入口，无单篇报道叙述；保留辅助产品资料',
            quotes([r'定价|价格套餐|订阅套餐|\bpricing\b|\bplans\b',*cta]),'PRODUCT_LANDING')

    headings=sum(str(p.get('kind','')).startswith('h') for p in document.get('paragraphs',[]))
    read_more=sum(bool(re.search(r'全文阅读|阅读更多|read more',part,re.I)) for part in texts)
    if headings>=3 and read_more>=3 and document.get('integrity_checks',{}).get('not_directory_page') is False:
        return result(False,'DIRECTORY','正文为多个标题/摘要/阅读全文入口组成的目录，不能当这些文章的完整正文',
            quotes([r'全文阅读|阅读更多|read more']), 'DISCOVERY_PAGE')
    return result(None,'UNKNOWN','现有正文不足以高置信排除为非文章；保留待核，不以长度、标题或日期缺失作否定',[])


classify_article_eligibility=article_eligibility


def embedded_pdf_target(article):
    checks=article.get('integrity_checks',{})
    if checks.get('not_unread_document_placeholder') is not False:return None
    documents=[asset for asset in article.get('assets',[]) if asset.get('type')=='pdf_document']
    urls=list(dict.fromkeys(a.get('url') for a in documents if a.get('url')))
    if len(urls)!=1:return None
    url=urls[0];parsed=urlsplit(url)
    if parsed.scheme not in ('https','http') or not parsed.hostname or parsed.username or parsed.password:return None
    return canonical_url(url)


def recover_embedded_pdf(article,*,fetcher=None,admit=None,evidence_dir=None):
    """Return improved document or the original with a precise recovery receipt.

    This does not save articles or change directory/account claims. The caller
    uses normal immutable save/extract operations. No provider credentials or
    source-authorizing session is sent to the PDF origin.
    """
    target=embedded_pdf_target(article)
    if not target or article.get('metadata',{}).get('content_storage_allowed') is not True:
        return article
    from wi_channels import consume_request,record_http_result,sanitize
    fetcher=fetcher or fetch_public;admit=admit or consume_request
    original=copy.deepcopy(article);meta=original.setdefault('metadata',{})
    receipt={'target_url':public_receipt_url(target),'request_sent':False,'attempted_at':datetime.now(timezone.utc).isoformat(),
             'parent_url':article['url'],'parent_response_sha256':meta.get('response_sha256'),
             'max_follow_depth':1,'is_wechat_original':False}
    host=urlsplit(target).hostname
    try:
        admit('official_articles',host=host)
        receipt['request_sent']=True
        raw=fetcher(target,respect_robots=True,timeout=18,max_bytes=MAX_BYTES)
        digest=hashlib.sha256(raw['body']).hexdigest()
        receipt.update(http_status=raw['status_code'],response_type=raw['content_type'],response_sha256=digest,
                       response_url=public_receipt_url(raw['url']))
        record_http_result('official_articles',raw['status_code'],raw['content_type'],host=host,
                           evidence={'request_sent':True,'method':'public_embedded_pdf','response_sha256':digest})
        if 'application/pdf' not in raw['content_type'].lower() or not raw['body'].lstrip().startswith(b'%PDF-'):
            receipt.update(status='UNSUPPORTED_RESPONSE',reason='PDF viewer target did not return PDF bytes; never treated as fulltext')
            meta['embedded_document_recovery']=receipt;return original
        folder=Path(evidence_dir) if evidence_dir else db.ROOT/'runtime'/'body-recovery'
        folder.mkdir(parents=True,exist_ok=True)
        path=folder/(digest+'.pdf')
        if not path.exists():path.write_bytes(raw['body'])
        receipt['raw_response_path']=str(path)
        recovered=import_file('embedded.pdf',raw['body'],article['url'],True)
        receipt.update(status=recovered['integrity_status'],pdf_checks=recovered['integrity_checks'])
        if not recovered['analysis_allowed']:
            meta['embedded_document_recovery']=receipt;return original
        recovered.update(url=article['url'],source_kind=article['source_kind'],title=article['title'],
            published_at=article.get('published_at'),publisher=article.get('publisher',''),author=article.get('author',''),
            original_url=article.get('original_url',''),acquisition_method='public_embedded_pdf')
        # The PDF text is readable; charts, graphics and the viewer media remain
        # separate and unverified, including PDFs containing vector graphics.
        recovered['assets']=[*recovered.get('assets',[]),{'type':'pdf_document','url':target,'verified':False,
            'reason':'All extractable PDF page text retrieved; visual/figure completeness not independently checked'}]
        recovered['integrity_status']='TEXT_COMPLETE_ASSETS_PARTIAL'
        recovered['metadata']={**meta,'provider':'public_embedded_pdf','content_storage_allowed':True,
            'fulltext_source_url':public_receipt_url(raw['url']),'embedded_document_recovery':receipt,
            'completeness_scope':'extractable_pdf_text_all_pages; original_website_source; figures_unverified',
            'account_identity_verified':False}
        return recovered
    except Exception as exc:
        if getattr(exc,'limiter_origin','')=='LOCAL_PACING':raise
        receipt.update(status=getattr(exc,'channel_state','') or 'DOCUMENT_FETCH_FAILED',error_type=type(exc).__name__,
            error=sanitize(str(exc)),http_status=getattr(exc,'status_code',None),response_type=getattr(exc,'content_type',''))
        if getattr(exc,'admission_blocked',False):receipt['request_sent']=False
        if getattr(exc,'status_code',None):
            record_http_result('official_articles',exc.status_code,getattr(exc,'content_type',''),host=host,
                retry_after=getattr(exc,'retry_after',None),evidence={'request_sent':receipt['request_sent'],'method':'public_embedded_pdf'})
        meta['embedded_document_recovery']=receipt
        return original


def audit_saved_article_chain(run_dir):
    """Read-only snapshot of each row behind the 132 denominator and all leads."""
    from collections import Counter
    import wi_delivery
    data=wi_delivery.read_snapshot();compiled=wi_delivery.compile_snapshot(data)
    originals=[r for r in compiled['directory'] if r['scope_membership']=='FROZEN_SCOPE'
        and r['window'] in ('HISTORICAL','INCREMENTAL') and r['relevance']=='RELATED']
    article_map={r['id']:r for r in data['articles']}
    jobs=data['jobs'];by_article={}
    for item in originals:
        current=article_map.get(item.get('article_id'),{});doc=current.get('document',{})
        related=[j for j in jobs if j.get('payload',{}).get('directory_id')==item['id']
            or (item.get('article_id') and j.get('result',{}).get('article_id')==item['article_id'])]
        by_article[item['id']]={**item,'actual_document_text_chars':len(doc.get('markdown','')),
            'paragraph_count':len(doc.get('paragraphs',[])),'assets_count':len(doc.get('assets',[])),
            'unverified_assets':sum(not a.get('verified',False) for a in doc.get('assets',[])),
            'integrity_checks':doc.get('integrity_checks',{}),'metadata':doc.get('metadata',{}),
            'jobs':[{k:j.get(k) for k in ('id','kind','status','channel_id','network_attempts','error','payload','result')} for j in related]}
    result={'observed_at':datetime.now(timezone.utc).isoformat(),'database_read_only':True,'network_requests':0,
        'overview':compiled['overview'],'related_denominator_rows':list(by_article.values()),
        'related_by_source':dict(Counter(r['source_kind'] for r in originals)),
        'related_text_complete':sum(r['integrity_status'] in wi_delivery.TEXT_STATES for r in originals),
        'all_directories':compiled['directory'],'channels':data['collection_channels'],
        'host_holds':data['channel_host_holds'],'identity_observations':data['source_identity_observations'],
        'history_month_states':dict(Counter(r['status'] for r in data['history_coverage'])),
        'original_article_summary':[{'id':r['id'],'url':r['url'],'source_kind':r['source_kind'],'title':r['title'],
            'integrity_status':r['integrity_status'],'analysis_allowed':r['analysis_allowed']} for r in data['articles']]}
    folder=Path(run_dir);folder.mkdir(parents=True,exist_ok=True);path=folder/'article-chain-diagnosis.json'
    if path.exists():raise RuntimeError('Existing diagnosis evidence is preserved')
    path.write_text(json.dumps(wi_delivery.sanitize(result),ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    return {'path':str(path),'related_rows':len(originals),'related_by_source':result['related_by_source'],
            'all_related_text_complete':result['related_text_complete'],'overview':compiled['overview']['stats']}
