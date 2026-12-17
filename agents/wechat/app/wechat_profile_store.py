"""Atomic publication of validated company profiles with original snapshots."""
import uuid
from datetime import datetime, timezone
from psycopg.types.json import Jsonb

from wechat_ai_taxonomy import VERSION, parent_sector
from wechat_llm_profile import validate_evidence
from wechat_profile_sources import readable


def publish_profile(connection, job, response):
    if job["source_snapshot"].get("evidence_mode") == "EXACT_SAVED_EXCERPTS_ONLY":
        return publish_excerpt_sector_profile(connection, job, response)
    current_job = connection.execute(
        "SELECT *,lease_expires_at>now() AS lease_valid FROM wechat_agent_business.llm_profile_jobs WHERE job_id=%s FOR UPDATE",
        (job["job_id"],),
    ).fetchone()
    if (not current_job or current_job["status"] != "RUNNING"
            or current_job["lease_token"] != job["lease_token"] or not current_job["lease_valid"]):
        raise ValueError("JOB_LEASE_LOST")
    company = connection.execute(
        "SELECT * FROM wechat_agent_business.companies WHERE company_id=%s FOR UPDATE",
        (job["company_id"],),
    ).fetchone()
    snapshot = current_job["source_snapshot"]
    if company["standard_name"] != snapshot["company"]["standard_name"]:
        raise ValueError("COMPANY_IDENTITY_CHANGED")
    articles = snapshot["selection"]["articles"]
    for article in sorted(articles, key=lambda item: item["id"]):
        current = connection.execute(
            "SELECT content_hash,integrity_status,document->>'markdown' AS body FROM articles WHERE id=%s FOR SHARE",
            (article["id"],),
        ).fetchone()
        if (not current or current["content_hash"] != article["content_hash"]
                or current["body"] != article["body"]
                or not readable({"body": current["body"],
                                 "integrity_status": current["integrity_status"]})):
            raise ValueError("SOURCE_VERSION_CHANGED")
    result = validate_evidence(response["result"], articles)
    version_id = uuid.uuid4().hex
    extracted_at = datetime.now(timezone.utc).isoformat()
    model_info = response["model_info"]
    fields = {
        name: None if value is None else {
            **value, "model_provider": model_info.get("provider"),
            "model_name": model_info.get("model"),
            "prompt_version": response["prompt_version"],
            "extraction_status": "SOURCE_REPORTED", "extracted_at": extracted_at,
        } for name, value in result["fields"].items()
    }
    incomplete_ids = set(snapshot["selection"].get("provider_partial_ids") or [])
    profile = {**result, "fields": fields, "model_info": model_info,
               "source_completeness": ("PROVIDER_FULL_TEXT" if incomplete_ids
                                       else "VERIFIED_STRUCTURE"),
               "prompt_version": response["prompt_version"], "extracted_at": extracted_at}
    sector = result["primary_sector"]
    status = "SOURCE_REPORTED" if sector else "PRIMARY_SECTOR_PENDING"
    if result["identity_status"] != "CONFIRMED":
        status = "IDENTITY_PENDING"
        sector = None
    previous = connection.execute(
        "SELECT version_id,primary_sector,classification_version FROM wechat_agent_business.company_llm_profiles WHERE company_id=%s",
        (job["company_id"],),
    ).fetchone()
    if snapshot.get("review_of") and (not previous or previous["version_id"] != snapshot["review_of"]):
        raise ValueError("REVIEW_VERSION_CHANGED")
    connection.execute(
        """INSERT INTO wechat_agent_business.company_llm_profile_versions
           (version_id,company_id,job_id,original_company,new_profile,previous_sector,
            new_sector,previous_classification_version,new_classification_version,source_snapshot)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (version_id,job["company_id"],job["job_id"],Jsonb(company),Jsonb(profile),
         previous["primary_sector"] if previous else company["primary_sector"],
         sector,previous["classification_version"] if previous else None,
         VERSION,Jsonb(snapshot)),
    )
    connection.execute(
        """INSERT INTO wechat_agent_business.company_llm_profiles
           (company_id,version_id,profile,primary_sector,parent_sector,classification_status,classification_version)
           VALUES(%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT(company_id) DO UPDATE SET version_id=excluded.version_id,
           profile=excluded.profile,primary_sector=excluded.primary_sector,parent_sector=excluded.parent_sector,
           classification_status=excluded.classification_status,
           classification_version=excluded.classification_version,updated_at=now()""",
        (job["company_id"],version_id,Jsonb(profile),sector,parent_sector(sector),status,VERSION),
    )
    connection.execute(
        """UPDATE wechat_agent_business.llm_profile_jobs SET status='COMPLETED',result=%s,
           lease_token=NULL,lease_expires_at=NULL,error_code=NULL,updated_at=now() WHERE job_id=%s""",
        (Jsonb({"version_id":version_id,"classification_status":status}),job["job_id"]),
    )
    return {"version_id": version_id, "classification_status": status}


def publish_excerpt_sector_profile(connection, job, response):
    """Publish a sector-only profile backed by exact saved article excerpts."""
    from wechat_profile_excerpt import validate_excerpt_result, resolved_excerpt_evidence
    current_job = connection.execute(
        "SELECT *,lease_expires_at>now() AS lease_valid FROM wechat_agent_business.llm_profile_jobs WHERE job_id=%s FOR UPDATE",
        (job["job_id"],),
    ).fetchone()
    if (not current_job or current_job["status"] != "RUNNING"
            or current_job["lease_token"] != job["lease_token"] or not current_job["lease_valid"]):
        raise ValueError("JOB_LEASE_LOST")
    snapshot = current_job["source_snapshot"]
    company = connection.execute(
        "SELECT * FROM wechat_agent_business.companies WHERE company_id=%s FOR UPDATE",
        (job["company_id"],),
    ).fetchone()
    if not company or company["standard_name"] != snapshot["company"]["standard_name"]:
        raise ValueError("COMPANY_IDENTITY_CHANGED")
    result = validate_excerpt_result(response["result"], snapshot)
    for article in snapshot["selection"]["articles"]:
        current = connection.execute(
            "SELECT content_hash,integrity_status,document->>'markdown' AS body FROM articles WHERE id=%s FOR SHARE",
            (article["id"],),
        ).fetchone()
        if (not current or current["content_hash"] != article["content_hash"]
                or current["integrity_status"] != article["integrity_status"]):
            raise ValueError("SOURCE_VERSION_CHANGED")
        for item in [*article["identity_contexts"], *article["evidence_quotes"]]:
            quote = item["quote"]
            if current["body"][item["start_offset"]:item["end_offset"]] != quote:
                raise ValueError("SOURCE_EXCERPT_CHANGED")
    previous = connection.execute(
        "SELECT version_id,primary_sector,classification_version FROM wechat_agent_business.company_llm_profiles WHERE company_id=%s FOR UPDATE",
        (job["company_id"],),
    ).fetchone()
    if previous:
        raise ValueError("EXCERPT_PROFILE_ALREADY_EXISTS")
    identity_evidence = resolved_excerpt_evidence(snapshot, result, "identity_evidence_ids")
    classification_evidence = resolved_excerpt_evidence(snapshot, result, "classification_evidence_ids")
    sector = result["primary_sector"]
    status = ("IDENTITY_PENDING" if result["identity_status"] == "PENDING"
              else "SOURCE_REPORTED" if sector else "PRIMARY_SECTOR_PENDING")
    profile = {
        "identity_status": result["identity_status"],
        "fields": {name: None for name in (
            "core_business", "core_products", "core_technology",
            "application_scenario", "competitive_advantage")},
        "primary_sector": sector, "classification_basis": result["classification_basis"],
        "classification_evidence": classification_evidence,
        "identity_evidence": identity_evidence,
        "technology_tags": result["technology_tags"], "conflicts": [],
        "source_scope": "EXACT_SAVED_EXCERPTS_ONLY",
        "model_info": response["model_info"], "prompt_version": response["prompt_version"],
        "extracted_at": datetime.now(timezone.utc).isoformat(),
    }
    version_id = uuid.uuid4().hex
    connection.execute(
        """INSERT INTO wechat_agent_business.company_llm_profile_versions
           (version_id,company_id,job_id,original_company,new_profile,previous_sector,
            new_sector,previous_classification_version,new_classification_version,source_snapshot)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (version_id,job["company_id"],job["job_id"],Jsonb(company),Jsonb(profile),
         company["primary_sector"],sector,None,VERSION,Jsonb(snapshot)),
    )
    connection.execute(
        """INSERT INTO wechat_agent_business.company_llm_profiles
           (company_id,version_id,profile,primary_sector,parent_sector,classification_status,classification_version)
           VALUES(%s,%s,%s,%s,%s,%s,%s)""",
        (job["company_id"],version_id,Jsonb(profile),sector,parent_sector(sector),status,VERSION),
    )
    connection.execute(
        """UPDATE wechat_agent_business.llm_profile_jobs SET status='COMPLETED',result=%s,
           lease_token=NULL,lease_expires_at=NULL,error_code=NULL,updated_at=now() WHERE job_id=%s""",
        (Jsonb({"version_id":version_id,"classification_status":status,
                "source_scope":"EXACT_SAVED_EXCERPTS_ONLY"}),job["job_id"]),
    )
    return {"version_id": version_id, "classification_status": status,
            "source_scope": "EXACT_SAVED_EXCERPTS_ONLY"}


def rollback_profile(connection, company_id, expected_version_id):
    """Roll back only the caller's observed current revision under a row lock."""
    company = connection.execute(
        "SELECT company_id FROM wechat_agent_business.companies WHERE company_id=%s FOR UPDATE",
        (company_id,),
    ).fetchone()
    if not company:
        raise ValueError("COMPANY_NOT_FOUND")
    current = connection.execute(
        "SELECT * FROM wechat_agent_business.company_llm_profiles WHERE company_id=%s FOR UPDATE",
        (company_id,),
    ).fetchone()
    if not current or current["version_id"] != expected_version_id:
        raise ValueError("PROFILE_VERSION_CHANGED")
    connection.execute(
        """UPDATE wechat_agent_business.company_llm_profile_versions SET rolled_back_at=now()
           WHERE version_id=%s AND company_id=%s AND rolled_back_at IS NULL""",
        (expected_version_id,company_id),
    )
    previous = connection.execute(
        """SELECT * FROM wechat_agent_business.company_llm_profile_versions
           WHERE company_id=%s AND rolled_back_at IS NULL
           ORDER BY applied_at DESC,version_id DESC LIMIT 1""", (company_id,),
    ).fetchone()
    if previous:
        sector = previous["new_sector"]
        status = "SOURCE_REPORTED" if sector else "PRIMARY_SECTOR_PENDING"
        if previous["new_profile"]["identity_status"] != "CONFIRMED":
            status = "IDENTITY_PENDING"
        connection.execute(
            """UPDATE wechat_agent_business.company_llm_profiles SET version_id=%s,
               profile=%s,primary_sector=%s,parent_sector=%s,classification_status=%s,
               classification_version=%s,updated_at=now() WHERE company_id=%s""",
            (previous["version_id"],Jsonb(previous["new_profile"]),sector,parent_sector(sector),
             status,previous["new_classification_version"],company_id),
        )
    else:
        connection.execute(
            "DELETE FROM wechat_agent_business.company_llm_profiles WHERE company_id=%s",
            (company_id,),
        )
    connection.execute(
        """UPDATE wechat_agent_business.llm_profile_jobs SET status='ROLLED_BACK',updated_at=now()
           WHERE job_id=(SELECT job_id FROM wechat_agent_business.company_llm_profile_versions
                         WHERE version_id=%s)""", (expected_version_id,),
    )
    return {"restored_version_id": previous["version_id"] if previous else None,
            "rolled_back_version_id": expected_version_id}
