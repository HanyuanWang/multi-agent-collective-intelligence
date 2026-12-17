"""Read models for current, evidence-backed company detail panels."""
from wechat_ai_taxonomy import LABELS
from wechat_profile_completeness import validated_profile_fields


def load_profiles(connection, company_ids):
    if not company_ids:
        return {}
    rows = connection.execute(
        """SELECT p.*,v.source_snapshot,c.standard_name
           FROM wechat_agent_business.company_llm_profiles p
           LEFT JOIN wechat_agent_business.company_llm_profile_versions v USING(version_id)
           JOIN wechat_agent_business.companies c ON c.company_id=p.company_id
           WHERE p.company_id=ANY(%s) AND (v.rolled_back_at IS NULL
             OR p.profile->>'source_scope'='AI_ARTICLE_EXTRACT')""",
        (list(company_ids),),
    ).fetchall()
    # AI article extraction publishes its own snapshot inside the profile.
    for row in rows:
        if not row.get("source_snapshot"):
            row["source_snapshot"] = (row["profile"] or {}).get("source_snapshot")
    rows = [row for row in rows if row.get("source_snapshot")]
    article_ids = sorted({a["id"] for row in rows
                          for a in row["source_snapshot"]["selection"]["articles"]})
    versions = {a["id"]: a for a in connection.execute(
        "SELECT id,content_hash,integrity_status,document->>'markdown' AS body FROM articles WHERE id=ANY(%s)",
        (article_ids,),
    ).fetchall()}
    result = {}
    for row in rows:
        if row["standard_name"] != row["source_snapshot"]["company"]["standard_name"]:
            result[row["company_id"]] = {"status": "COMPANY_IDENTITY_CHANGED"}
            continue
        sources = row["source_snapshot"]["selection"]["articles"]
        if row["profile"].get("source_scope") in {"EXACT_SAVED_EXCERPTS_ONLY", "AI_ARTICLE_EXTRACT"}:
            references = [
                {"article_id": article["id"], "content_hash": article["content_hash"],
                 "integrity_status": article["integrity_status"], **excerpt}
                for article in sources
                for key in ("identity_contexts", "evidence_quotes")
                for excerpt in article.get(key, [])]
            current = bool(references) and all(
                ref["article_id"] in versions
                and versions[ref["article_id"]]["content_hash"] == ref["content_hash"]
                and versions[ref["article_id"]]["integrity_status"] == ref["integrity_status"]
                and versions[ref["article_id"]]["body"][ref["start_offset"]:ref["end_offset"]]
                    == ref.get("evidence_text", ref.get("quote"))
                for ref in references)
        else:
            current = bool(sources) and all(
                a["id"] in versions and versions[a["id"]]["content_hash"] == a["content_hash"]
                and versions[a["id"]]["integrity_status"] in {"FULL_VERIFIED", "TEXT_COMPLETE_ASSETS_PARTIAL"}
                for a in sources)
        if not current:
            result[row["company_id"]] = {"status": "SOURCE_VERSION_CHANGED"}
            continue
        profile = row["profile"]
        result[row["company_id"]] = {
            "status": row["classification_status"],
            "version_id": row["version_id"],
            "classification_version": row["classification_version"],
            "primary_sector": row["primary_sector"],
            "sector_label": LABELS.get(row["primary_sector"]),
            "parent_sector": row["parent_sector"],
            "classification_basis": (profile.get("classification_basis") or
                ("现有可核验摘录不足以确认企业主营业务及唯一主赛道，保留待确认。"
                 if row["classification_status"] == "PRIMARY_SECTOR_PENDING" else None)),
            "classification_evidence": profile.get("classification_evidence", []),
            "fields": validated_profile_fields(profile),
            "technology_tags": profile.get("technology_tags", []),
            "conflicts": profile.get("conflicts", []),
            "model_info": profile.get("model_info"),
            "prompt_version": profile.get("prompt_version"),
            "source_scope": profile.get("source_scope", "FULL_ARTICLE"),
            "updated_at": row["updated_at"],
        }
    return result
