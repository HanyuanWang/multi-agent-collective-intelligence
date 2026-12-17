"""Low-token sector review from exact, saved WeChat evidence excerpts.

This path never treats a partial article as a full article and never fills core
business fields. It can publish a primary sector only when the saved quotes
directly support company identity and company-level business classification.
"""
import json
import uuid
from copy import deepcopy
from collections import defaultdict

from psycopg.types.json import Jsonb
from jsonschema import Draft202012Validator

from wechat_ai_taxonomy import LABELS, VERSION, parent_sector
from wechat_profile_queue import config_fingerprint
from wechat_profile_sources import input_fingerprint

PROMPT_VERSION = "YX-SECTOR-EXACT-EXCERPTS-1.2"
SCHEMA = {
    "type": "object",
    "properties": {
        "company_id": {"type": "string", "minLength": 1},
        "identity_status": {"enum": ["CONFIRMED", "PENDING"]},
        "identity_evidence_ids": {"type": "array", "items": {"type": "string"}, "uniqueItems": True},
        "primary_sector": {"enum": [None, *LABELS]},
        "classification_basis": {"type": ["string", "null"]},
        "classification_evidence_ids": {"type": "array", "items": {"type": "string"}, "uniqueItems": True},
        "technology_tags": {"type": "array", "items": {"type": "string"}, "uniqueItems": True},
    },
    "required": ["company_id", "identity_status", "identity_evidence_ids", "primary_sector",
                 "classification_basis", "classification_evidence_ids", "technology_tags"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """只使用输入中逐字摘录的公众号原文片段判断，不使用模型记忆、外部知识或文章未提供的信息。
输入明确标注正文可能不完整；不得将摘录当作全文。不要提取或推断核心业务、创始人、融资或其他未提供的字段。
先确认摘录是否确实指向目标企业；名称相同但主体不清时 identity_status=PENDING，并将主赛道设为null。
主赛道必须有原文直接支持企业的核心产品/主营业务。单个功能、新产品、融资新闻、行业标签、媒体提及或关联企业不证明整家公司主营，证据不足时返回null。
仅可选择A1-A2、B1-B2、C1-C5：A1算力硬件；A2数据/开发/模型工程工具；B1通用基础模型研发或API；B2跨行业通用Agent平台；C1物理机器人及机器人智能（脑机接口本身不属于C1）；C2服务科学研究/实验/发现；C3特定行业AI；C4跨行业通用企业软件；C5主要面向个人消费者的AI应用。
identity_evidence_ids 只能选择 identity_contexts 中以 name: 开头的 ID。classification_evidence_ids 只能选择 evidence_quotes 中的原始摘录 ID，严禁使用 name: ID。不得改写或生成引文。分类依据必须说明所给片段为何支持企业主营；不能证明主营时 primary_sector=null。
返回符合JSON Schema的单个对象。"""
BATCH_SYSTEM_PROMPT = SYSTEM_PROMPT.replace(
    "返回符合JSON Schema的单个对象。",
    "输入包含多家公司，逐家公司独立判断，绝不跨公司借用身份、引文或结论。只返回一个JSON对象，包含results数组；数组中每家公司恰好一个结果，company_id必须与输入完全一致。",
)


def schema_for_snapshot(snapshot):
    """Constrain model citations to IDs actually present in this job snapshot."""
    schema = deepcopy(SCHEMA)
    articles = snapshot["selection"]["articles"]
    identity_ids = sorted({item["evidence_id"] for article in articles
                           for item in article["identity_contexts"]})
    quote_ids = sorted({item["evidence_id"] for article in articles
                        for item in article["evidence_quotes"]})
    schema["properties"]["identity_evidence_ids"]["items"] = {
        "type": "string", "enum": identity_ids}
    schema["properties"]["classification_evidence_ids"]["items"] = {
        "type": "string", "enum": quote_ids}
    return schema


def schema_for_batch(snapshots):
    """Use a compact batch schema while limiting every output to known IDs."""
    schema = deepcopy(SCHEMA)
    company_ids = sorted({item["company"]["company_id"] for item in snapshots})
    identity_ids = sorted({entry["evidence_id"] for snapshot in snapshots
                           for article in snapshot["selection"]["articles"]
                           for entry in article["identity_contexts"]})
    quote_ids = sorted({entry["evidence_id"] for snapshot in snapshots
                        for article in snapshot["selection"]["articles"]
                        for entry in article["evidence_quotes"]})
    schema["properties"]["company_id"] = {"enum": company_ids}
    schema["properties"]["identity_evidence_ids"]["items"] = {
        "type": "string", "enum": identity_ids}
    schema["properties"]["classification_evidence_ids"]["items"] = {
        "type": "string", "enum": quote_ids}
    return {"type": "object", "properties": {
        "results": {"type": "array", "items": schema,
                    "minItems": len(company_ids), "maxItems": len(company_ids)}},
        "required": ["results"], "additionalProperties": False}


def excerpt_batch_messages(snapshots):
    companies = []
    for snapshot in snapshots:
        companies.append({
            "company": snapshot["company"],
            "articles": [{
                "id": article["id"], "title": article["title"],
                "url": article["url"], "publisher": article["publisher"],
                "integrity_status": article["integrity_status"],
                "identity_contexts": article["identity_contexts"],
                "evidence_quotes": article["evidence_quotes"],
            } for article in snapshot["selection"]["articles"]],
        })
    return [{"role": "system", "content": BATCH_SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps({"companies": companies}, ensure_ascii=False)}]


def validate_excerpt_batch_result(result, snapshots):
    Draft202012Validator(schema_for_batch(snapshots)).validate(result)
    expected = {snapshot["company"]["company_id"]: snapshot for snapshot in snapshots}
    returned = [item["company_id"] for item in result["results"]]
    if len(set(returned)) != len(expected) or set(returned) != set(expected):
        raise ValueError("EXCERPT_BATCH_COMPANY_SET_MISMATCH")
    for item in result["results"]:
        validate_excerpt_result(item, expected[item["company_id"]])
    return {item["company_id"]: item for item in result["results"]}


def _identity_names(connection, company):
    rows = connection.execute(
        "SELECT alias FROM wechat_agent_business.company_aliases WHERE company_id=%s ORDER BY alias",
        (company["company_id"],),
    ).fetchall()
    names = {company["standard_name"], *(r["alias"] for r in rows)}
    return sorted((n.strip() for n in names if n and len(n.strip()) >= 2), key=len, reverse=True)


def collect_quote_candidates(connection, *, company_ids=None, limit=20):
    """Collect compact exact excerpts and identity contexts; skip existing profiles."""
    predicate = """AND NOT EXISTS (
               SELECT 1 FROM wechat_agent_business.llm_profile_jobs prior
               WHERE prior.company_id=c.company_id AND prior.prompt_version=%s
                 AND prior.status NOT IN ('SUPERSEDED','ROLLED_BACK'))"""
    params = [PROMPT_VERSION]
    if company_ids:
        predicate += " AND c.company_id=ANY(%s)"
        params.append(list(company_ids))
    row_limit = max(64, max(1, int(limit)) * 8) if company_ids else max(1, int(limit)) * 8
    params.append(row_limit)
    rows = connection.execute(
        f"""SELECT c.company_id,c.standard_name,e.evidence_id,e.article_id,e.field_name,
                  e.quote,e.start_offset,e.end_offset,e.content_hash,e.verification_status,
                  a.title,a.url,a.publisher,a.integrity_status,a.content_hash AS current_hash,
                  a.document->>'markdown' AS body
           FROM wechat_agent_business.company_profile_evidence e
           JOIN wechat_agent_business.companies c USING(company_id)
           JOIN articles a ON a.id=e.article_id
           WHERE e.field_name IN ('product','ai_track','core_technology')
             AND a.url LIKE 'https://mp.weixin.qq.com/%%'
             AND e.content_hash=a.content_hash AND e.start_offset>=0
             AND e.end_offset>e.start_offset
             AND substring(a.document->>'markdown' FROM e.start_offset+1
                           FOR e.end_offset-e.start_offset)=e.quote
             AND NOT EXISTS (SELECT 1 FROM wechat_agent_business.company_llm_profiles p
                             WHERE p.company_id=c.company_id)
             {predicate}
           ORDER BY c.company_id,e.field_name,e.article_id,e.start_offset LIMIT %s""", params
    ).fetchall()
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["company_id"]].append(dict(row))

    candidates = []
    for company_id, evidence_rows in grouped.items():
        company = {"company_id": company_id, "standard_name": evidence_rows[0]["standard_name"]}
        names = _identity_names(connection, company)
        items = {}
        score = 0
        for row in evidence_rows:
            body = row.get("body") or ""
            identity_name = next((name for name in names if name in body), None)
            if not identity_name:
                continue
            occurrence = body.find(identity_name)
            context_start = max(0, occurrence - 100)
            context_end = min(len(body), occurrence + len(identity_name) + 120)
            context = body[context_start:context_end]
            identity_id = "name:" + row["article_id"] + ":" + str(occurrence)
            entry = items.setdefault(row["article_id"], {
                "id": row["article_id"], "title": row["title"], "url": row["url"],
                "publisher": row["publisher"], "content_hash": row["current_hash"],
                "integrity_status": row["integrity_status"],
                "identity_contexts": [], "evidence_quotes": [],
            })
            if not any(x["evidence_id"] == identity_id for x in entry["identity_contexts"]):
                entry["identity_contexts"].append({
                    "evidence_id": identity_id, "identity_name": identity_name,
                    "quote": context, "start_offset": context_start,
                    "end_offset": context_end,
                })
            quote = row["quote"]
            quote_id = row["evidence_id"]
            if not any(x["evidence_id"] == quote_id for x in entry["evidence_quotes"]):
                entry["evidence_quotes"].append({
                    "evidence_id": quote_id, "field_name": row["field_name"],
                    "quote": quote, "start_offset": row["start_offset"],
                    "end_offset": row["end_offset"],
                    "verification_status": row["verification_status"],
                })
            score += 3 if identity_name in quote else 1
            score += 2 if identity_name in (row["title"] or "") else 0
        articles = list(items.values())
        # Keep only a few complete, exact source excerpts. Repeated stored
        # snippets are ranked by direct company mention, field relevance, and
        # length; source text is never rewritten or truncated.
        def article_rank(article):
            direct = any(context["identity_name"] in quote["quote"]
                         for context in article["identity_contexts"]
                         for quote in article["evidence_quotes"])
            titled = any(context["identity_name"] in (article["title"] or "")
                         for context in article["identity_contexts"])
            return (not direct, not titled, article["id"])

        articles.sort(key=article_rank)
        articles = articles[:3]
        field_rank = {"product": 0, "core_technology": 1, "ai_track": 2}
        quote_candidates = []
        for article in articles:
            contexts = article["identity_contexts"]
            identity_context = min(
                contexts,
                key=lambda item: (item["identity_name"] != company["standard_name"],
                                  -len(item["identity_name"]), item["start_offset"]),
            )
            article["identity_contexts"] = [identity_context]
            for quote in article["evidence_quotes"]:
                if len(quote["quote"]) > 1200:
                    continue
                direct = any(context["identity_name"] in quote["quote"]
                             for context in contexts)
                titled = any(context["identity_name"] in (article["title"] or "")
                             for context in contexts)
                quote_candidates.append((
                    (not direct, not titled, field_rank.get(quote["field_name"], 9),
                     len(quote["quote"]), article["id"], quote["start_offset"]),
                    article, quote,
                ))
        quote_candidates.sort(key=lambda item: item[0])
        chosen = []
        chosen_fields = set()
        # Prefer one direct, compact excerpt for each available evidence field.
        for _, article, quote in quote_candidates:
            field = quote["field_name"]
            if field not in chosen_fields:
                chosen.append((article, quote))
                chosen_fields.add(field)
            if len(chosen) >= 3:
                break
        # One additional quote can clarify a primary product or core technology.
        for _, article, quote in quote_candidates:
            if len(chosen) >= 4:
                break
            if any(existing["evidence_id"] == quote["evidence_id"]
                   for _, existing in chosen):
                continue
            if sum(1 for source, _ in chosen if source["id"] == article["id"]) >= 2:
                continue
            chosen.append((article, quote))
        for article in articles:
            article["evidence_quotes"] = [quote for source, quote in chosen
                                          if source["id"] == article["id"]]
        articles = [article for article in articles if article["evidence_quotes"]]
        quote_count = sum(len(article["evidence_quotes"]) for article in articles)
        if not articles or not quote_count:
            continue
        candidates.append({"company": {**company, "aliases": names},
                           "selection": {"status": "EXACT_SAVED_EXCERPTS_ONLY",
                                         "articles": articles}, "score": score})
    candidates.sort(key=lambda x: (-x["score"], x["company"]["company_id"]))
    return candidates[:limit]


def enqueue_excerpt_reviews(connection, config, *, company_ids=None, limit=20):
    if company_ids:
        # Query each requested company separately. A global evidence-row limit
        # can otherwise let one company with many duplicate snippets starve the
        # rest of a small batch.
        candidates = []
        for company_id in company_ids:
            candidates.extend(collect_quote_candidates(
                connection, company_ids=[company_id], limit=1))
            if len(candidates) >= max(1, int(limit)):
                break
        candidates.sort(key=lambda item: (-item["score"], item["company"]["company_id"]))
        candidates = candidates[:max(1, int(limit))]
    else:
        candidates = collect_quote_candidates(connection, limit=limit)
    admitted = []
    for candidate in candidates:
        snapshot = {"evidence_mode": "EXACT_SAVED_EXCERPTS_ONLY",
                    "company": candidate["company"], "selection": candidate["selection"]}
        result = connection.execute(
            """INSERT INTO wechat_agent_business.llm_profile_jobs
               (job_id,company_id,input_hash,prompt_version,classification_version,
                model_config_hash,source_snapshot,status,error_code,max_attempts)
               VALUES(%s,%s,%s,%s,%s,%s,%s,'QUEUED',NULL,%s)
               ON CONFLICT(company_id,input_hash,prompt_version,classification_version,model_config_hash)
               DO NOTHING RETURNING job_id""",
            (uuid.uuid4().hex, candidate["company"]["company_id"],
             input_fingerprint(candidate["company"], snapshot), PROMPT_VERSION, VERSION,
             config_fingerprint(config), Jsonb(snapshot), config.max_retries + 1),
        ).fetchone()
        if result:
            admitted.append(result["job_id"])
    return {"eligible": len(candidates), "enqueued": len(admitted), "job_ids": admitted}


def excerpt_messages(snapshot):
    payload = {"company": snapshot["company"], "articles": [
        {"id": a["id"], "title": a["title"], "url": a["url"],
         "publisher": a["publisher"], "integrity_status": a["integrity_status"],
         "identity_contexts": a["identity_contexts"],
         "evidence_quotes": a["evidence_quotes"]}
        for a in snapshot["selection"]["articles"]]}
    return [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]


def validate_excerpt_result(result, snapshot):
    Draft202012Validator(schema_for_snapshot(snapshot)).validate(result)
    company = snapshot["company"]
    if result["company_id"] != company["company_id"]:
        raise ValueError("EXCERPT_COMPANY_ID_MISMATCH")
    articles = snapshot["selection"]["articles"]
    identities = {x["evidence_id"]: (article, x)
                  for article in articles for x in article["identity_contexts"]}
    quotes = {x["evidence_id"]: (article, x)
              for article in articles for x in article["evidence_quotes"]}
    if not set(result["identity_evidence_ids"]).issubset(identities):
        raise ValueError("UNKNOWN_IDENTITY_EXCERPT")
    if not set(result["classification_evidence_ids"]).issubset(quotes):
        raise ValueError("UNKNOWN_CLASSIFICATION_EXCERPT")
    names = [company["standard_name"], *company.get("aliases", [])]
    if result["identity_status"] == "CONFIRMED":
        if not result["identity_evidence_ids"]:
            raise ValueError("EXCERPT_IDENTITY_EVIDENCE_REQUIRED")
        for evidence_id in result["identity_evidence_ids"]:
            _, evidence = identities[evidence_id]
            if evidence["identity_name"] not in names or evidence["identity_name"] not in evidence["quote"]:
                raise ValueError("EXCERPT_IDENTITY_TEXT_MISMATCH")
    if result["identity_status"] == "PENDING" and (
            result["primary_sector"] or result["classification_evidence_ids"] or result["technology_tags"]):
        raise ValueError("PENDING_IDENTITY_HAS_CLASSIFICATION")
    if result["primary_sector"]:
        if (result["identity_status"] != "CONFIRMED"
                or not result["classification_evidence_ids"]
                or not result["classification_basis"]):
            raise ValueError("EXCERPT_CLASSIFICATION_EVIDENCE_REQUIRED")
    return result


def resolved_excerpt_evidence(snapshot, result, key):
    requested = set(result[key])
    resolved = []
    contexts = snapshot["selection"]["articles"]
    for article in contexts:
        for field in ("identity_contexts", "evidence_quotes"):
            for item in article[field]:
                if item["evidence_id"] not in requested:
                    continue
                resolved.append({
                    "article_id": article["id"], "source_title": article["title"],
                    "source_url": article["url"], "source_account": article["publisher"],
                    "content_hash": article["content_hash"],
                    "integrity_status": article["integrity_status"],
                    "evidence_text": item["quote"],
                    "start_offset": item["start_offset"], "end_offset": item["end_offset"],
                    "attribution": "THIRD_PARTY_REPORT",
                    "excerpt_id": item["evidence_id"],
                    "field_name": item.get("field_name", "company_identity"),
                })
    return resolved
