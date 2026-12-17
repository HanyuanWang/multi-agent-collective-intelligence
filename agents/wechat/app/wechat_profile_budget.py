"""Account for every attempted API request, including unknown usage on failures."""
import uuid
from psycopg.types.json import Jsonb


def reserve_call(connection, job, config, estimated_tokens, token_limit, call_limit):
    connection.execute("SELECT pg_advisory_xact_lock(hashtext('wechat-profile-budget'))")
    totals = connection.execute(
        """SELECT count(*) FILTER(WHERE status<>'LOCAL_VALIDATION') calls,
           COALESCE(sum(CASE WHEN status='LOCAL_VALIDATION' THEN 0
               WHEN input_tokens IS NOT NULL AND output_tokens IS NOT NULL THEN input_tokens+output_tokens
               ELSE reserved_tokens END),0) tokens
           FROM wechat_agent_business.llm_profile_calls WHERE provider='local-codex'"""
    ).fetchone()
    if totals["calls"] >= call_limit or totals["tokens"] + estimated_tokens > token_limit:
        return None
    call_id = uuid.uuid4().hex
    connection.execute(
        """INSERT INTO wechat_agent_business.llm_profile_calls
           (call_id,job_id,provider,model_name,status,reserved_tokens)
           VALUES(%s,%s,%s,%s,'STARTED',%s)""",
        (call_id,job["job_id"],config.provider,config.model,estimated_tokens),
    )
    return call_id


def finish_call(connection, call_id, status, usage=None, error_code=None):
    usage = usage if isinstance(usage, dict) else {}
    incoming = usage.get("input_tokens", usage.get("prompt_tokens"))
    outgoing = usage.get("output_tokens", usage.get("completion_tokens"))
    unknown = usage.get("unknown_usage_turns")
    if type(unknown) is not int or unknown < 0:
        unknown = 0
    if unknown:
        incoming = None
        outgoing = None
        error_code = (error_code or "USAGE_UNKNOWN") + ":" + str(unknown) + "_TURNS"
    if type(incoming) is not int or incoming < 0:
        incoming = None
    if type(outgoing) is not int or outgoing < 0:
        outgoing = None
    connection.execute(
        """UPDATE wechat_agent_business.llm_profile_calls
           SET status=%s,input_tokens=%s,output_tokens=%s,usage=%s,
               error_code=%s,finished_at=now()
           WHERE call_id=%s AND status IN ('STARTED','RECEIVED')""",
        (status,incoming,outgoing,Jsonb(usage),error_code,call_id),
    )
