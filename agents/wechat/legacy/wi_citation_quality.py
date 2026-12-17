
"""Pure citation admission checks. A retained pointer is never fact verification."""
from __future__ import annotations
import re
from urllib.parse import urlsplit, unquote

CITATION_RULE_VERSION = 'citation-quality-1.0'
_NAV = {
 'home','homepage','about','about us','company','contact','contact us','careers','career','jobs',
 'news','newsroom','blog','blogs','research','resources','products','solutions','pricing',
 'login','log in','sign in','sign up','signup','register','subscribe','newsletter','search',
 'privacy','privacy policy','terms','terms of service','terms of use','cookie policy','cookies',
 'legal','accessibility','support','help','press','press room','events','all articles','read more',
 '首页','网站首页','返回首页','新浪首页','关于我们','联系我们','加入我们','招聘','帮助','帮助中心','用户协议',
 '服务协议','隐私政策','隐私保护','使用条款','免责声明','广告服务','商务合作','合作伙伴','网站地图','返回顶部',
 '登录','注册','退出','订阅','订阅我们','新闻','新闻中心','更多','了解更多','阅读全文','上篇','下篇','上一篇','下一篇',
 '财经','股票','基金','期货','外汇','债券','黄金','保险','银行','理财','信托','港股','美股','新股','科创板','创业板',
 '行情','行情中心','行情首页','大宗交易','现货报价','ETF期权','etf期权','期权','专家坐堂','黄金分析','股吧','微博','博客',
 '新浪简介','新浪招聘','新浪广告','sina english','新浪财经','金融','财经首页','手机新浪网','新浪网导航'
}
_NAV.update({'版权所有','招聘信息','网站律师','产品答疑','about sina','高清解盘','cftc持仓','板块行情',
 '期指持仓','业绩预告','经济数据','商品持仓','期货入门','现货白银','黄金吧','期货名人','机构评论','基金对比',
 '财报查询','我的自选','操盘必读','财经头条作者库','新浪财经意见反馈留言板'})
_SOCIAL = {'x.com','twitter.com','linkedin.com','facebook.com','instagram.com','weibo.com','youtube.com','tiktok.com','bsky.app'}
_SOCIAL_ANCHOR={'x','twitter','linkedin','facebook','instagram','youtube','tiktok','weibo','微博','关注我们','follow us','social','follow'}
_LEGAL = re.compile(r'^/(?:[a-z]{2}(?:-[a-z]{2})?/)?(?:privacy(?:-policy|-notice)?|terms(?:-of-(?:use|service))?|cookie(?:s|-policy|-notice)?|legal|accessibility)(?:[/.]|$)',re.I)
_AUTH = re.compile(r'^/(?:[a-z]{2}/)?(?:login|logout|signin|sign-in|signup|sign-up|register|registration|account/login|auth/login)(?:[/.]|$)',re.I)
_CONTACT = re.compile(r'^/(?:[a-z]{2}/)?(?:contact(?:-us|us)?|careers?|jobs?|about(?:-us|us)?|sitemap|advertis(?:e|ing|ement)|help|support)(?:[/.]|$)',re.I)
_NAV_PATH = re.compile(r'^/(?:[a-z]{2}/)?(?:news|newsroom|blog|blogs|research|resources|products|solutions|pricing|press|events|search|tags?|category|categories|topics?)/?$',re.I)
_REFERENCE_ANCHOR = re.compile(r'(?:^来源[:： ]|原文(?:链接|地址)?|原始(?:报告|论文|数据|来源)|参考(?:资料|文献)|论文|白皮书|技术报告|研究报告|benchmark|technical report|research paper|paper|dataset|source[:： ]|full report|read (?:the )?report|download (?:the )?report)',re.I)

def _text(value):
    return re.sub(r'\s+',' ',str(value or '')).strip().strip(' →↗»›|·：:').casefold()

def _host(value):
    return (value or '').lower().removeprefix('www.')

def _ui_quote(quote, anchor):
    quote = _text(quote)
    if not quote:
        return True
    if quote == _text(anchor) and len(quote) < 90:
        return True
    chunks = [_text(x) for x in re.split(r'[|·\n]+',quote)]
    return bool(chunks) and all(x in _NAV or x in _SOCIAL_ANCHOR for x in chunks if x)

def classify_citation(record: dict, document_url: str = '') -> dict:
    """Accept a research_citations row or extraction candidate; no IO and no truth claim.

    Body paragraph locations are retained as candidates, not certified here. Functional
    links are removable only without substantive body context. Unknown content links
    remain quarantined; this function never infers a supporting fact from a URL.
    """
    data = record.get('data') if isinstance(record.get('data'),dict) else record
    raw = str(record.get('url') or data.get('url') or '')
    anchor = str(data.get('anchor_text') or record.get('anchor_text') or '')
    quote = str(data.get('quote') or record.get('quote') or '')
    paragraph = data.get('paragraph_id') or record.get('paragraph_id')
    located = bool(paragraph and quote.strip())
    context_is_ui = _ui_quote(quote,anchor)
    checks = {'citation_rule_version':CITATION_RULE_VERSION,'has_body_location':located,
              'body_quote_validation':'not_performed_by_pure_classifier','anchor_text':anchor[:500],
              'relation':data.get('relation'),'supports_claim_verified':False,
              'independent_access_performed':False}
    def verdict(status,code,reason):
        return {'quality_status':status,'reason_code':code,'reason':reason,'checks':checks}
    try:
        parsed=urlsplit(raw)
        host=_host(parsed.hostname)
        path=unquote(parsed.path or '/')
    except (ValueError,TypeError):
        return verdict('QUARANTINED','CITATION_INVALID_URL','链接无法按公开HTTP地址解析；保留原始记录待复核')
    checks.update({'host':host,'path':path[:800],'has_query':bool(parsed.query),'has_substantive_body_context':located and not context_is_ui})
    if parsed.scheme not in ('http','https') or not host:
        return verdict('QUARANTINED','CITATION_INVALID_URL','缺乏有效HTTP来源地址，不作为可用出处')
    # A reference in meaningful body prose takes precedence over menu-like URL names.
    if located and not context_is_ui:
        return verdict('ACTIVE','BODY_LOCATED_REFERENCE_CANDIDATE','有正文段落及原句定位的引用候选；仍须核对原文与其对具体主张的支持')
    lower_path=path.casefold()
    if (host in ('x.com','twitter.com') and lower_path.startswith(('/intent/','/share'))) or \
       (host.endswith('linkedin.com') and lower_path.startswith(('/sharearticle','/sharing/'))) or \
       (host.endswith('facebook.com') and lower_path.startswith(('/sharer','/share.php','/dialog/share'))) or \
       (host.endswith('pinterest.com') and lower_path.startswith('/pin/create')):
        return verdict('REMOVED','SOCIAL_SHARE_ACTION','社交分享操作入口，不是原始资料或可核验发言')
    anchor_key=_text(anchor)
    if host.split('.')[0] in ('login','signin','accounts','passport','sso') or _AUTH.search(path):
        return verdict('REMOVED','AUTH_OR_SIGNUP_UI','登录、注册或会话入口且无实质正文引用，不作为研究出处')
    if _LEGAL.search(path) and (anchor_key in _NAV or not anchor_key or re.search(r'privacy|terms|cookie|隐私|条款|协议',anchor_key)):
        return verdict('REMOVED','LEGAL_COOKIE_FOOTER','隐私、条款或Cookie页的页脚链接；没有实质正文引文支持其为研究证据')
    if _CONTACT.search(path) and (anchor_key in _NAV or not anchor_key):
        return verdict('REMOVED','CONTACT_OR_COMPANY_NAV','联系、招聘、关于或帮助菜单链接；保留在原始页面而不作文章出处')
    if _NAV_PATH.fullmatch(path) and anchor_key in _NAV:
        return verdict('REMOVED','SITE_NAVIGATION_LINK','网站栏目或功能导航，没有原文出处位置')
    if anchor_key in _NAV and (host.endswith('sina.com.cn') or host.endswith('sina.cn') or host in ('sina.com','sina.cn')):
        return verdict('REMOVED','MARKET_OR_PORTAL_MENU','门户栏目、行情或服务菜单，不是本篇研究的原始出处')
    pieces=[x for x in path.split('/') if x]
    if host in _SOCIAL:
        post = (host in ('x.com','twitter.com') and len(pieces)>=3 and pieces[1]=='status') or \
               (host=='linkedin.com' and (lower_path.startswith('/posts/') or '/feed/update/' in lower_path)) or \
               (host=='weibo.com' and len(pieces)>=2 and pieces[0].isdigit() and pieces[1] not in ('home','profile')) or \
               (host=='youtube.com' and (lower_path=='/watch' and 'v=' in parsed.query or lower_path.startswith('/shorts/'))) or \
               (host=='bsky.app' and '/post/' in lower_path) or \
               (host=='instagram.com' and len(pieces)>=2 and pieces[0] in ('p','reel','tv')) or \
               (host=='tiktok.com' and len(pieces)>=3 and pieces[1]=='video')
        if post:
            return verdict('ACTIVE','SPECIFIC_PUBLIC_STATEMENT_CANDIDATE','具体公开发言或视频的候选链接；并非独立核验，正文与权限须另核对')
        profile=(len(pieces)<=1 or host=='linkedin.com' and len(pieces)<=2 and pieces[0] in ('company','in','school') or
                 host=='weibo.com' and len(pieces)<=2 and pieces[0] in ('u','n') or \
                 host=='youtube.com' and len(pieces)<=2 and pieces[0] in ('channel','c','user') or \
                 host=='youtube.com' and len(pieces)<=2 and pieces[0].startswith('@'))
        if profile or anchor_key in _SOCIAL_ANCHOR:
            return verdict('REMOVED','SOCIAL_PROFILE_OR_FOLLOW_UI','社交主页、账号或关注按钮且无实质正文引文，不能当具体发言证据')
        return verdict('QUARANTINED','SOCIAL_TARGET_UNCLEAR','社交链接无法确定是否具体公开发言，保留候选等待定位')
    if host in ('blog.sina.com.cn','guba.sina.com.cn') and re.match(r'^/u/[^/]+/?$',path):
        return verdict('REMOVED','SOCIAL_PROFILE_OR_FOLLOW_UI','博客或股吧用户主页且没有实质正文引用，不是具体原始发言')
    if path in ('','/') and anchor_key in _NAV:
        return verdict('REMOVED','HOME_OR_FOOTER_NAV','首页或页脚导航链接，不是可定位原始文章')
    primary_pointer=(host=='arxiv.org' and re.match(r'^/(?:abs|pdf|html)/\d',path)) or \
       host in ('doi.org','dx.doi.org') and path.startswith('/10.') or \
       host=='openreview.net' and lower_path in ('/forum','/pdf') and 'id=' in parsed.query or \
       host.endswith('aclanthology.org') and len(pieces)>=1 or \
       lower_path.endswith('.pdf') or \
       host=='github.com' and len(pieces)>=2 and pieces[0] not in ('login','signup','features','topics','explore','pricing')
    if primary_pointer:
        return verdict('ACTIVE','PRIMARY_RESOURCE_POINTER_CANDIDATE','论文、报告或具体项目资料链接候选；原始性、正文和主张支持尚未核验')
    if _REFERENCE_ANCHOR.search(anchor):
        return verdict('ACTIVE','EXPLICIT_REFERENCE_LABEL_CANDIDATE','页面明确标为来源、论文或报告；仅保留出处声明候选，不当成来源已读或事实已核实')
    if document_url:
        try:
            origin=urlsplit(document_url)
            if _host(origin.hostname)==host and origin.path.rstrip('/')==parsed.path.rstrip('/') and origin.query==parsed.query:
                return verdict('QUARANTINED','SELF_LINK_WITHOUT_REFERENCE_CONTEXT','指回本篇或本页锚点，未形成外部原始出处关系')
        except ValueError:
            pass
    return verdict('QUARANTINED','UNLOCATED_LINK_REQUIRES_REVIEW','链接缺少实质正文位置，无法区分参考来源、推荐文章或页面导航；不得当已核验出处')

