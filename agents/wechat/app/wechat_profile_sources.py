"""Read current, company-linked source bodies without changing raw evidence."""
import hashlib
import json

COMPLETE_STATUSES = {"FULL_VERIFIED", "TEXT_COMPLETE_ASSETS_PARTIAL"}
# 授权 MCP 返回的正文没有微信官方页面结构可核验，历史上统一标 PARTIAL_CONTENT，
# 结果是 2400+ 家公司被判 NO_COMPLETE_BODY、结构化字段永远为空。
# 只要正文长度达到实质文章规模就允许提取；字段仍须逐字命中 quote 才能发布，
# 发布结果会记录 source_completeness 供页面区分"官方核验"与"服务商全文"。
PROVIDER_FULL_TEXT_STATUS = "PARTIAL_CONTENT"
PROVIDER_FULL_TEXT_MIN_CHARS = 800


def readable(article):
    body = (article.get("body") or "").strip()
    if not body:
        return False
    status = article["integrity_status"]
    if status in COMPLETE_STATUSES:
        return True
    return status == PROVIDER_FULL_TEXT_STATUS and len(body) >= PROVIDER_FULL_TEXT_MIN_CHARS


def linked_sources(connection, company_id):
    linked = connection.execute(
        """WITH linked AS (
             SELECT f.article_id,f.content_hash,f.start_offset,f.end_offset,f.quote
             FROM wechat_agent_business.financing_events e
             JOIN wechat_agent_business.financing_evidence f USING(event_id)
             WHERE e.company_id=%s AND f.field_name='funding_event'
             UNION
             SELECT article_id,content_hash,start_offset,end_offset,quote
             FROM wechat_agent_business.company_profile_evidence WHERE company_id=%s
           )
           SELECT DISTINCT a.id,a.title,a.url,a.publisher,a.content_hash,
                  a.integrity_status,a.document->>'markdown' AS body
           FROM linked f JOIN articles a ON a.id=f.article_id AND a.content_hash=f.content_hash
           WHERE f.start_offset>=0 AND f.end_offset>f.start_offset
             AND substring(a.document->>'markdown' FROM f.start_offset+1
                 FOR f.end_offset-f.start_offset)=f.quote
             AND a.url LIKE 'https://mp.weixin.qq.com/%%'
           ORDER BY a.id""", (company_id,company_id)
    ).fetchall()
    # Name matches discover candidates only; the extraction contract must confirm identity.
    candidates = connection.execute(
        """WITH names AS (
             SELECT standard_name AS name FROM wechat_agent_business.companies WHERE company_id=%s
             UNION SELECT alias FROM wechat_agent_business.company_aliases WHERE company_id=%s
           ) SELECT a.id,a.title,a.url,a.publisher,a.content_hash,a.integrity_status,
                    a.document->>'markdown' AS body
           FROM articles a
           WHERE a.integrity_status IN ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL','PARTIAL_CONTENT')
             AND a.url LIKE 'https://mp.weixin.qq.com/%%'
             AND EXISTS(SELECT 1 FROM wechat_agent_business.article_memberships m
                        WHERE m.article_id=a.id AND m.agent_id='investment')
             AND EXISTS(SELECT 1 FROM names n WHERE length(trim(n.name))>=4
                        AND position(n.name in a.document->>'markdown')>0)
           ORDER BY a.id""", (company_id,company_id)
    ).fetchall()
    by_id = {a['id']: {**a, 'match_basis': 'EXACT_NAME_CANDIDATE'} for a in candidates}
    by_id.update({a['id']: {**a, 'match_basis': 'VALIDATED_EVIDENCE_LINK'} for a in linked})
    return [by_id[key] for key in sorted(by_id)]


def select_sources(articles, company_name, source_priorities=None,
                   max_articles=3, max_characters=90000):
    """Rank readable full bodies, preserving text and tracking omitted sources."""
    priorities = source_priorities or {}
    complete = [article for article in articles if readable(article)]
    ranked = sorted(complete, key=lambda article: (
        priorities.get(article["publisher"], 4),
        0 if article["integrity_status"] in COMPLETE_STATUSES else 1,
        -min(article["body"].count(company_name), 20),
        -min(len(article["body"]), 20000), article["id"],
    ))
    selected = []
    characters = 0
    for article in ranked:
        if len(selected) >= max_articles:
            break
        if characters + len(article["body"]) <= max_characters:
            selected.append(article)
            characters += len(article["body"])
    selected_ids = {article["id"] for article in selected}
    if selected:
        status = "READY"
    elif complete:
        status = "SOURCE_EXCEEDS_CONTEXT_BUDGET"
    elif articles:
        status = "NO_COMPLETE_BODY"
    else:
        status = "NO_CURRENT_LINKED_ARTICLE"
    return {"status": status, "articles": selected,
            "linked_count": len(articles), "complete_count": len(complete),
            "provider_partial_ids": [a["id"] for a in selected
                                     if a["integrity_status"] == PROVIDER_FULL_TEXT_STATUS],
            "omitted_article_ids": [a["id"] for a in articles if a["id"] not in selected_ids]}


def input_fingerprint(company, selection):
    """Identity and all relevant source versions invalidate successful cache entries."""
    payload = {"company": company, "sources": selection}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
