"""Run exact-excerpt company reviews in one local Codex call per small batch."""
import json
import uuid

from psycopg.types.json import Jsonb

from wechat_profile_budget import finish_call, reserve_call
from wechat_profile_excerpt import (
    PROMPT_VERSION, excerpt_batch_messages, schema_for_batch,
    validate_excerpt_result,
)
from wechat_profile_queue import config_fingerprint, finish_failure
from wechat_profile_store import publish_profile


def _claim_jobs(database, config, company_ids, batch_size):
    claimed = []
    lease_seconds = max(600, int(config.timeout) + 120)
    with database.connection() as connection:
        rows = connection.execute(
            """SELECT * FROM wechat_agent_business.llm_profile_jobs
               WHERE company_id=ANY(%s) AND prompt_version=%s
                 AND model_config_hash=%s AND status IN ('QUEUED','RETRY')
                 AND next_attempt_at<=now()
                 AND source_snapshot->>'evidence_mode'='EXACT_SAVED_EXCERPTS_ONLY'
               ORDER BY created_at,job_id LIMIT %s FOR UPDATE SKIP LOCKED""",
            (company_ids, PROMPT_VERSION, config_fingerprint(config), batch_size),
        ).fetchall()
        for row in rows:
            token = uuid.uuid4().hex
            job = connection.execute(
                """UPDATE wechat_agent_business.llm_profile_jobs
                   SET status='RUNNING',attempts=attempts+1,lease_token=%s,
                       lease_expires_at=now()+(%s * interval '1 second'),updated_at=now()
                   WHERE job_id=%s RETURNING *""",
                (token, lease_seconds, row["job_id"]),
            ).fetchone()
            claimed.append(dict(job))
    return claimed


def run_excerpt_batch(database, provider, token_limit, call_limit, batch_size, company_ids):
    if not 1 <= batch_size <= 20:
        raise ValueError("BATCH_SIZE_MUST_BE_1_TO_20")
    if not company_ids:
        raise ValueError("COMPANY_IDS_REQUIRED")
    if (provider.config.provider != "local-codex"
            or provider.config.protocol != "codex-exec"):
        raise ValueError("LOCAL_CODEX_PROVIDER_REQUIRED")
    jobs = _claim_jobs(database, provider.config, list(dict.fromkeys(company_ids)), batch_size)
    if not jobs:
        return {"status": "IDLE", "model_calls": 0, "results": []}

    snapshot_bytes = sum(len(json.dumps(job["source_snapshot"], ensure_ascii=False).encode("utf-8"))
                         for job in jobs)
    estimate = snapshot_bytes + provider.config.max_output_tokens + (
        32000 if provider.config.protocol == "codex-exec" else 12000)
    with database.connection() as connection:
        call_id = reserve_call(connection, jobs[0], provider.config,
                               estimate, token_limit, call_limit)
        if call_id is None:
            for job in jobs:
                connection.execute(
                    """UPDATE wechat_agent_business.llm_profile_jobs
                       SET status='BUDGET_PAUSED',attempts=attempts-1,
                           lease_token=NULL,lease_expires_at=NULL,
                           error_code='CALL_BUDGET_EXHAUSTED',updated_at=now()
                       WHERE job_id=%s AND status='RUNNING' AND lease_token=%s""",
                    (job["job_id"], job["lease_token"]),
                )
            return {"status": "BUDGET_PAUSED", "model_calls": 0, "results": []}

    snapshots = [job["source_snapshot"] for job in jobs]
    try:
        response = provider.generate_structured(
            excerpt_batch_messages(snapshots), schema_for_batch(snapshots))
    except Exception as exc:
        usage = getattr(exc, "usage", None)
        retryable = bool(getattr(exc, "retryable", False))
        error_code = str(exc)[:120] or "BATCH_EXTRACTION_ERROR"
        with database.connection() as connection:
            finish_call(connection, call_id, "FAILED", usage, error_code)
            results = []
            for job in jobs:
                state = finish_failure(connection, job, error_code, retryable)
                results.append({"job_id": job["job_id"],
                                "status": state["status"] if state else "LEASE_LOST"})
        return {"status": "FAILED", "model_calls": 1, "results": results}

    result_items = response["result"].get("results", [])
    by_id = {}
    invalid = {}
    for item in result_items:
        company_id = item.get("company_id")
        if company_id in by_id:
            invalid[company_id] = "DUPLICATE_COMPANY_RESULT"
        else:
            by_id[company_id] = item
    expected_ids = {job["company_id"] for job in jobs}
    for company_id in set(by_id) - expected_ids:
        invalid[company_id] = "UNKNOWN_COMPANY_RESULT"
    valid = {}
    for job in jobs:
        company_id = job["company_id"]
        item = by_id.get(company_id)
        if item is None:
            invalid[company_id] = "MISSING_COMPANY_RESULT"
            continue
        if company_id in invalid:
            continue
        try:
            validate_excerpt_result(item, job["source_snapshot"])
            valid[company_id] = item
        except Exception as exc:
            invalid[company_id] = str(exc)[:120] or "INVALID_COMPANY_RESULT"

    model_info = response.get("model_info", {})
    with database.connection() as connection:
        finish_call(connection, call_id, "RECEIVED", response.get("usage"))
        for job in jobs:
            company_id = job["company_id"]
            if company_id in invalid:
                connection.execute(
                    """UPDATE wechat_agent_business.llm_profile_jobs
                       SET status='REVIEW_REQUIRED',error_code=%s,lease_token=NULL,
                           lease_expires_at=NULL,updated_at=now()
                       WHERE job_id=%s AND status='RUNNING' AND lease_token=%s""",
                    (invalid[company_id], job["job_id"], job["lease_token"]),
                )
            else:
                received = {"result": valid[company_id], "usage": None,
                            "model_info": model_info, "prompt_version": PROMPT_VERSION}
                connection.execute(
                    """UPDATE wechat_agent_business.llm_profile_jobs
                       SET received_response=%s,updated_at=now()
                       WHERE job_id=%s AND status='RUNNING' AND lease_token=%s""",
                    (Jsonb(received), job["job_id"], job["lease_token"]),
                )

    results = [{"company_id": company_id, "status": "REVIEW_REQUIRED",
                "error": error} for company_id, error in invalid.items()
               if company_id in expected_ids]
    for job in jobs:
        company_id = job["company_id"]
        if company_id not in valid:
            continue
        item_response = {"result": valid[company_id], "model_info": model_info,
                         "prompt_version": PROMPT_VERSION}
        try:
            with database.connection() as connection:
                published = publish_profile(connection, job, item_response)
            results.append({"job_id": job["job_id"], "status": "COMPLETED", **published})
        except ValueError as exc:
            with database.connection() as connection:
                finish_failure(connection, job, str(exc), False)
            results.append({"job_id": job["job_id"], "status": "REVIEW_REQUIRED",
                            "error": str(exc)})
        except Exception:
            with database.connection() as connection:
                finish_failure(connection, job, "PROFILE_PUBLICATION_FAILED", True)
            results.append({"job_id": job["job_id"], "status": "RETRY"})

    completed = sum(item["status"] == "COMPLETED" for item in results)
    return {"status": "COMPLETED" if completed == len(jobs) else "PARTIAL",
            "model_calls": 1, "results": results}
