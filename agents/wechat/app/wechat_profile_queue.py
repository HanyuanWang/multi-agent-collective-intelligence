"""Durable company-profile work admission with source-version idempotency."""
import hashlib
import json
import uuid

from psycopg.types.json import Jsonb
from wechat_ai_taxonomy import VERSION
from wechat_llm_profile import PROMPT_VERSION
from wechat_profile_sources import linked_sources, select_sources, input_fingerprint


def config_fingerprint(config):
    # Credentials are deliberately excluded from persisted identifiers.
    settings = {key: getattr(config, key) for key in (
        "provider", "base_url", "model", "protocol", "temperature", "max_output_tokens")}
    return hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()


def enqueue_company(connection, company, config, source_priorities=None):
    connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",
                       ("wechat-profile-admission:" + company["company_id"],))
    articles = linked_sources(connection, company["company_id"])
    selection = select_sources(articles, company["standard_name"], source_priorities)
    versions = [{"id": a["id"], "content_hash": a["content_hash"],
                 "integrity_status": a["integrity_status"]} for a in articles]
    aliases = connection.execute(
        "SELECT alias FROM wechat_agent_business.company_aliases WHERE company_id=%s ORDER BY alias",
        (company["company_id"],),
    ).fetchall()
    identity = {"company_id": company["company_id"], "standard_name": company["standard_name"],
                "aliases": [row["alias"] for row in aliases]}
    snapshot = {"company": identity, "selection": selection,
                "all_source_versions": versions}
    digest = input_fingerprint(identity, snapshot)
    status = "QUEUED" if selection["status"] == "READY" else "REVIEW_REQUIRED"
    error = None if status == "QUEUED" else selection["status"]
    row = connection.execute(
        """INSERT INTO wechat_agent_business.llm_profile_jobs
           (job_id,company_id,input_hash,prompt_version,classification_version,
            model_config_hash,source_snapshot,status,error_code,max_attempts)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT(company_id,input_hash,prompt_version,classification_version,model_config_hash)
           DO NOTHING RETURNING job_id,status""",
        (uuid.uuid4().hex, company["company_id"], digest, PROMPT_VERSION, VERSION,
         config_fingerprint(config), Jsonb(snapshot), status, error, config.max_retries + 1),
    ).fetchone()
    if row:
        connection.execute(
            """UPDATE wechat_agent_business.llm_profile_jobs SET status='SUPERSEDED',
               error_code='NEW_SOURCE_SNAPSHOT',updated_at=now()
               WHERE company_id=%s AND model_config_hash=%s AND job_id<>%s
               AND status IN ('QUEUED','RETRY','REVIEW_REQUIRED','BUDGET_PAUSED')""",
            (company['company_id'],config_fingerprint(config),row['job_id']),
        )
    return row or {"status": "ALREADY_ENQUEUED"}


def claim_job(connection, config, lease_seconds=600):
    """Expired attempts are retried within the original configured attempt limit."""
    connection.execute(
        """UPDATE wechat_agent_business.llm_profile_jobs
           SET status=CASE WHEN attempts>=max_attempts THEN 'REVIEW_REQUIRED' ELSE 'QUEUED' END,
               error_code='WORKER_LEASE_EXPIRED',lease_token=NULL,lease_expires_at=NULL,
               updated_at=now()
           WHERE status='RUNNING' AND lease_expires_at<now()"""
    )
    return connection.execute(
        """UPDATE wechat_agent_business.llm_profile_jobs
           SET status='RUNNING',attempts=attempts+1,lease_token=%s,
               lease_expires_at=now()+(%s * interval '1 second'),updated_at=now()
           WHERE job_id=(SELECT job_id FROM wechat_agent_business.llm_profile_jobs
               WHERE status IN ('QUEUED','RETRY') AND next_attempt_at<=now()
                 AND attempts<max_attempts AND model_config_hash=%s
               ORDER BY created_at,job_id LIMIT 1 FOR UPDATE SKIP LOCKED)
           RETURNING *""",
        (uuid.uuid4().hex, max(lease_seconds, int(config.timeout) + 120), config_fingerprint(config)),
    ).fetchone()


def finish_failure(connection, job, code, retryable):
    status = "RETRY" if retryable and job["attempts"] < job["max_attempts"] else "REVIEW_REQUIRED"
    delay = min(3600, 30 * 2 ** min(job["attempts"], 7))
    return connection.execute(
        """UPDATE wechat_agent_business.llm_profile_jobs
           SET status=%s,error_code=%s,next_attempt_at=now()+(%s * interval '1 second'),
               lease_token=NULL,lease_expires_at=NULL,updated_at=now()
           WHERE job_id=%s AND lease_token=%s AND status='RUNNING'
           RETURNING job_id,status""",
        (status, code, delay, job["job_id"], job["lease_token"]),
    ).fetchone()
