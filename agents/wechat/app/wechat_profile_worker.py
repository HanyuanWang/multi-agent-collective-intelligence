"""One durable company extraction attempt per worker iteration."""
import json
from psycopg.types.json import Jsonb

from wechat_llm_profile import extract_company_profile
from wechat_llm_provider import ProviderError
from wechat_profile_budget import reserve_call, finish_call
from wechat_profile_queue import claim_job, finish_failure
from wechat_profile_store import publish_profile


def process_one(database, provider, token_limit, call_limit):
    config = provider.config
    with database.connection() as connection:
        job = claim_job(connection, config)
        if not job:
            return {"status": "IDLE"}
        snapshot = job["source_snapshot"]
        response = job.get("received_response")
        if response is None:
            # UTF-8 bytes provide a conservative reservation for mixed-language input.
            estimate = len(json.dumps(snapshot, ensure_ascii=False).encode("utf-8"))
            estimate += config.max_output_tokens + (32000 if config.protocol == "codex-exec" else 12000)
            call_id = reserve_call(connection, job, config, estimate, token_limit, call_limit)
            if call_id is None:
                connection.execute(
                    """UPDATE wechat_agent_business.llm_profile_jobs SET status='BUDGET_PAUSED',
                       attempts=attempts-1,lease_token=NULL,lease_expires_at=NULL,
                       error_code='CALL_BUDGET_EXHAUSTED',updated_at=now() WHERE job_id=%s""",
                    (job["job_id"],),
                )
                return {"status": "BUDGET_PAUSED"}
    if response is None:
        try:
            if snapshot.get("evidence_mode") == "EXACT_SAVED_EXCERPTS_ONLY":
                from wechat_profile_excerpt import (
                    excerpt_messages, validate_excerpt_result, PROMPT_VERSION,
                    schema_for_snapshot,
                )
                response = provider.generate_structured(excerpt_messages(snapshot),
                                                        schema_for_snapshot(snapshot))
                validate_excerpt_result(response["result"], snapshot)
                response["prompt_version"] = PROMPT_VERSION
            elif snapshot.get("review_of"):
                from wechat_profile_review import review_messages, REVIEW_VERSION, SCHEMA
                from wechat_llm_profile import validate_evidence
                response = provider.generate_structured(review_messages(snapshot["company"], snapshot["review_result"]), SCHEMA)
                validate_evidence(response["result"], snapshot["selection"]["articles"])
                response["prompt_version"] = REVIEW_VERSION
            else:
                response = extract_company_profile(provider, snapshot["company"],
                                                   snapshot["selection"]["articles"])
        except ProviderError as exc:
            with database.connection() as connection:
                finish_call(connection, call_id, "FAILED", exc.usage, str(exc))
                state = finish_failure(connection, job, str(exc), exc.retryable)
            return {"status": state["status"] if state else "LEASE_LOST", "job_id": job["job_id"]}
        except Exception:
            with database.connection() as connection:
                finish_call(connection, call_id, "FAILED", error_code="EXTRACTION_ERROR")
                finish_failure(connection, job, "EXTRACTION_ERROR", False)
            raise
        # Account for a successful API response even if subsequent publication fails.
        with database.connection() as connection:
            finish_call(connection, call_id, "RECEIVED", response.get("usage"))
            connection.execute(
                """UPDATE wechat_agent_business.llm_profile_jobs
                   SET received_response=%s,updated_at=now()
                   WHERE job_id=%s AND lease_token=%s AND status='RUNNING'""",
                (Jsonb(response), job["job_id"], job["lease_token"]),
            )
    try:
        with database.connection() as connection:
            published = publish_profile(connection, job, response)
    except ValueError as exc:
        with database.connection() as connection:
            finish_failure(connection, job, str(exc), False)
        return {"status": "REVIEW_REQUIRED", "job_id": job["job_id"], "error": str(exc)}
    except Exception:
        with database.connection() as connection:
            finish_failure(connection, job, "PROFILE_PUBLICATION_FAILED", True)
        raise
    return {"status": "COMPLETED", "job_id": job["job_id"], **published}


def process_batch(database, provider, token_limit, call_limit, batch_size=20):
    if not 1 <= batch_size <= 20:
        raise ValueError("BATCH_SIZE_MUST_BE_1_TO_20")
    results = []
    for _ in range(batch_size):
        result = process_one(database, provider, token_limit, call_limit)
        results.append(result)
        if result["status"] in {"IDLE", "BUDGET_PAUSED"}:
            break
    return results
